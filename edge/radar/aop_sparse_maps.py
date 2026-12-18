"""Shared point-cloud maps for the XRF55-compatible radar encoder."""

import numpy as np


CHANNELS, RANGE_BINS, VALUE_BINS = 5, 24, 24
SHAPE = (CHANNELS, RANGE_BINS, VALUE_BINS*2)


def sparse_maps(points):
    """Encode relative detection counts in range-angle and range-Doppler grids."""
    x, y, z, velocity = points[:, 1:5].T
    ranges = np.sqrt(x*x+y*y+z*z)
    angle = np.arctan2(x, y)
    block = (points[:, 0].astype(int)-1)//15
    keep = (block >= 0) & (block < CHANNELS) & (ranges >= 0.25) & (ranges < 8.0)
    ring = ((ranges[keep]-0.25)*RANGE_BINS/7.75).astype(int)
    angle_limit = np.deg2rad(85)
    angle_bin = np.clip(((angle[keep]+angle_limit)*VALUE_BINS/(2*angle_limit)).astype(int), 0, VALUE_BINS-1)
    vel_bin = np.clip(((velocity[keep]+6)*VALUE_BINS/12).astype(int), 0, VALUE_BINS-1)
    maps = np.zeros(SHAPE, dtype=np.float32)
    np.add.at(maps, (block[keep], ring, angle_bin), 1)
    np.add.at(maps, (block[keep], ring, VALUE_BINS+vel_bin), 1)
    counts = np.bincount(block[keep], minlength=CHANNELS)
    maps *= 32/np.maximum(counts, 8)[:, None, None]
    return np.log1p(maps)
