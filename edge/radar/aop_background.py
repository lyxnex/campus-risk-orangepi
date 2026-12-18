"""Shared fixed empty-room reference and residual presence rule."""

import numpy as np


RADIUS = 0.18
SLOW = 0.2
OCCUPANCY = 0.30
BLOCK_POINTS = 4
BLOCK_RATIO = 0.60
CALIBRATION_FRAMES = 30


def background(points, calibration_frames=CALIBRATION_FRAMES):
    p = points[(points[:, 0] <= calibration_frames) & (np.abs(points[:, 4]) < SLOW)]
    if not len(p):
        return np.zeros((0, 3))
    xyz = p[:, 1:4]
    grid = np.unique(np.round(xyz / .1), axis=0) * .1
    near = np.sum((xyz[:, None] - grid[None])**2, axis=2) <= RADIUS**2
    occupancy = np.array([len(np.unique(p[signal, 0])) / calibration_frames for signal in near.T])
    return grid[occupancy >= OCCUPANCY]


def retain(points, anchors):
    if not len(anchors):
        return np.ones(len(points), dtype=bool)
    distances = np.sum((points[:, None, 1:4] - anchors[None])**2, axis=2)
    return ~((np.abs(points[:, 4]) < SLOW) & np.any(distances <= RADIUS**2, axis=1))


def present(points, start, frames):
    counts = np.bincount(points[:, 0].astype(int) - start, minlength=frames)
    occupied = counts.reshape(-1, 15).sum(1) >= BLOCK_POINTS
    return bool(occupied.mean() >= BLOCK_RATIO)
