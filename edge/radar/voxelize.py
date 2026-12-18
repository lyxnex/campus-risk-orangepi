"""RadHAR 体素化（复刻官方 DataPreprocessing/voxels.py，向量化实现）。

原版语义（voxels.py `voxalize()` + `get_data()`，逐条对齐；边界语义经
tests 与原版三重循环逐字节对拍确认）：
  1. 每帧独立成体素：以该帧自身点集的 min/max 为包围盒，均分为
     10(x=前方/深度) × 32(y) × 32(z) 格，点落入格则该格计数 +1；
  2. 归格规则：bin = floor((v-min)/res) + 1（原版第 k 次迭代覆盖
     [min+(k-1)·res, min+k·res)，bin 0 恒空）；k 达到格数即终止，
     因此每轴顶部一格宽的切片 [min+(n-1)·res, max] 里的点被丢弃
     （v=max 的极值点必在其中）；
  3. min == max 的退化帧 / 空帧 → 全 0 体素（原版循环走不完、点全部
     不满足条件，等价于 0）；
  4. 60 个连续帧体素叠成样本 (60,10,32,32)，滑窗步进 10 帧；
  5. 强度/速度不参与体素化（原版 velocity 项已被注释掉）。

向量化实现与原版唯一的理论差异是浮点累加误差（原版用
`x_current = x_current + x_res` 累加边界，本实现用 `(v-min)/res` 直接
取格），仅可能影响恰好压在分界线上的点——tests 里有随机数据对拍。
"""

from __future__ import annotations

from collections.abc import Iterator, Sequence

import numpy as np

# 与 RadHAR 官方一致的固定形状（勿改，预训练模型按此训练）
VOXEL_DIMS = (10, 32, 32)          # (深度/前方, y, z)
FRAMES_PER_WINDOW = 60             # 30 FPS 采集时 = 2 秒
WINDOW_SLIDE = 10                  # 滑窗步进 10 帧 ≈ 0.33 s

_CLASS_NAMES = ("boxing", "jack", "jump", "squats", "walk")


def class_names() -> tuple[str, ...]:
    """模型输出 5 维 softmax 的类别顺序（= 官方 one_hot_encoding 的 sub_dirs）。"""
    return _CLASS_NAMES


def frame_voxel(points_xyz: np.ndarray,
                dims: tuple[int, int, int] = VOXEL_DIMS) -> np.ndarray:
    """单帧点云 (N,3) → 占用体素 (10,32,32) float32。

    points_xyz 列顺序必须是 (前方/深度, y, z)。radar_service 的点云
    (x,y,z) 中 **y 是正前方**（TI: Y = R·cos(az)·cos(el)），故喂入前
    需要按 (y, x, z) 重排——见 radhar_txt.py / infer.py 的默认映射。
    """
    nx, ny, nz = dims
    vox = np.zeros((nx, ny, nz), np.float32)
    pts = np.asarray(points_xyz, np.float64)
    if pts.ndim != 2 or pts.shape[0] == 0 or pts.shape[1] != 3:
        return vox  # 空帧/畸形帧 → 全 0（对应原版“无点可放”）

    mn = pts.min(axis=0)
    mx = pts.max(axis=0)
    span = mx - mn
    if np.any(span == 0):
        # 原版 res=0 时该轴循环耗尽（count 到格数上限），任何点都无法
        # 落格 → 全 0（单点帧/全同点帧即此情形，tests 对拍确认）
        return vox
    res = span / np.array([nx, ny, nz], np.float64)
    t = (pts - mn) / res
    # 原版循环第 k 次迭代覆盖区间 [min+(k-1)·res, min+k·res)（z_count=k），
    # 故归格 = floor(t)+1（bin 0 恒空）；k 达到格数即终止 → 每轴顶部
    # [min+(n-1)·res, max] 的点被丢弃（v=max 的极值点必在其中）。
    idx = np.floor(t) + 1.0
    keep = np.all(idx < np.array([nx, ny, nz]), axis=1)
    if not keep.any():
        return vox
    idx = idx[keep].astype(np.int64)
    np.add.at(vox, (idx[:, 0], idx[:, 1], idx[:, 2]), 1.0)
    return vox


def frame_voxel_reference(points_xyz: np.ndarray,
                          dims: tuple[int, int, int] = VOXEL_DIMS) -> np.ndarray:
    """官方三重循环的逐行移植——**仅供 tests 对拍**，慢一个数量级。"""
    nx, ny, nz = dims
    pixel = np.zeros([nx, ny, nz], np.float32)
    pts = np.asarray(points_xyz, np.float64)
    if pts.ndim != 2 or pts.shape[0] == 0 or pts.shape[1] != 3:
        return pixel
    x, y, z = pts[:, 0], pts[:, 1], pts[:, 2]
    x_min, x_max = x.min(), x.max()
    y_min, y_max = y.min(), y.max()
    z_min, z_max = z.min(), z.max()
    z_res = (z_max - z_min) / nz
    y_res = (y_max - y_min) / ny
    x_res = (x_max - x_min) / nx
    for i in range(pts.shape[0]):
        x_current = x_prev = x_min
        x_count = 0
        done = False
        while x_current <= x_max and x_count < nx and not done:
            y_prev = y_current = y_min
            y_count = 0
            while y_current <= y_max and y_count < ny and not done:
                z_prev = z_current = z_min
                z_count = 0
                while z_current <= z_max and z_count < nz and not done:
                    if (x[i] < x_current and y[i] < y_current
                            and z[i] < z_current and x[i] >= x_prev
                            and y[i] >= y_prev and z[i] >= z_prev):
                        pixel[x_count, y_count, z_count] += 1
                        done = True
                    z_prev = z_current
                    z_current += z_res
                    z_count += 1
                y_prev = y_current
                y_current += y_res
                y_count += 1
            x_prev = x_current
            x_current += x_res
            x_count += 1
    return pixel


def iter_windows(frame_voxels: Sequence[np.ndarray],
                 window: int = FRAMES_PER_WINDOW,
                 slide: int = WINDOW_SLIDE) -> Iterator[tuple[int, np.ndarray]]:
    """逐帧体素序列 → (起始帧序号, (60,10,32,32)) 样本流。

    与原版一致：帧按出现顺序 0..N-1 连续取窗，起始帧按 slide 步进，
    直到不足一整窗为止。
    """
    n = len(frame_voxels)
    start = 0
    while start + window <= n:
        yield start, np.stack(frame_voxels[start:start + window])
        start += slide


def voxelize_windows(frames_xyz: Sequence[np.ndarray],
                     window: int = FRAMES_PER_WINDOW,
                     slide: int = WINDOW_SLIDE) -> np.ndarray:
    """便利封装：逐帧体素化 + 全部窗口堆成 (W,60,10,32,32)。"""
    voxels = [frame_voxel(f) for f in frames_xyz]
    windows = [w for _, w in iter_windows(voxels, window, slide)]
    if not windows:
        return np.zeros((0, window, *VOXEL_DIMS), np.float32)
    return np.stack(windows)
