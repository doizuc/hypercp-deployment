from datetime import datetime, timedelta
from pathlib import Path
from typing import Iterable

import numpy as np
import pandas as pd


_AERONET_FIELDS = {
    'AOT560': 'AOD_560nm',
    'angstrom': '440-870_Angstrom_Exponent',
    'Oz': 'Ozone(Dobson)',
}


def raw_coverage_bounds(
    raw_directories: Iterable[Path],
) -> tuple[datetime, datetime]:
    raw_directories = tuple(Path(directory) for directory in raw_directories)
    raw_files = sorted(
        raw_file
        for directory in raw_directories
        for raw_file in directory.iterdir()
        if raw_file.is_file() and raw_file.name.endswith('.mlb.xz')
    )
    if not raw_files:
        raise FileNotFoundError(
            'No .mlb.xz raw files found in: '
            + ', '.join(str(directory) for directory in raw_directories)
        )

    timestamps = []
    for raw_file in raw_files:
        try:
            _, date, time = raw_file.name.removesuffix('.mlb.xz').rsplit('_', 2)
            timestamps.append(datetime.strptime(f'{date}_{time}', '%Y%m%d_%H%M%S'))
        except ValueError as error:
            raise ValueError(
                f'Unexpected raw filename timestamp: {raw_file.name}'
            ) from error

    start = min(timestamps).replace(hour=0, minute=0, second=0, microsecond=0)
    end = max(timestamps) + timedelta(hours=1)
    return start, end


def raw_coverage_days(raw_directories: Iterable[Path]) -> pd.DatetimeIndex:
    start, end = raw_coverage_bounds(raw_directories)
    return pd.date_range(
        start=start,
        end=end,
        freq='D',
    )


def mask_interp(time_target, time_source, data_source, max_gap_hours=3):
    data_source = data_source.to_numpy(float) if isinstance(data_source, pd.Series) else data_source
    time_target = time_target.to_numpy('datetime64[ns]') if isinstance(time_target, pd.Series) else time_target
    time_source = time_source.to_numpy('datetime64[ns]') if isinstance(time_source, pd.Series) else time_source
    time_target = time_target.astype('datetime64[ns]').astype(np.int64)
    time_source = time_source.astype('datetime64[ns]').astype(np.int64)

    # Remove NaT/NaN from source data
    valid_source = ~np.isnan(data_source) & (time_source != np.datetime64('NaT').astype('datetime64[ns]').astype(np.int64))
    time_source = time_source[valid_source]
    data_source = data_source[valid_source]
    if len(time_source) == 0:
        return np.full_like(time_target, np.nan, dtype=float)

    # compute gaps between consecutive aeronet samples (in seconds)
    diffs_s = (time_source[1:] - time_source[:-1]) / 1e9
    allowed_intervals = diffs_s <= (max_gap_hours * 3600)  # True where gap <= X hours

    # find insertion indices for each wind timestamp
    right = np.searchsorted(time_source, time_target)
    left = right - 1

    # exact-match cases (wind timestamp equals an aeronet sample)
    match_right, valid = np.zeros_like(right, dtype=bool), right < len(time_source)
    match_right[valid] = time_target[valid] == time_source[right[valid]]
    match_left, valid = np.zeros_like(left, dtype=bool), 0 <= left
    match_left[valid] = time_target[valid] == time_source[left[valid]]
    exact_match = match_left | match_right

    # allowed if exact match or falls between two aeronet samples with gap <= 3h
    between_allowed, valid = np.zeros_like(left, dtype=bool), (left >= 0) & (left < len(allowed_intervals))
    between_allowed[valid] = allowed_intervals[left[valid]]
    allowed = exact_match | between_allowed

    # Interpolate and mask
    data_target = np.interp(time_target, time_source, data_source, left=np.nan, right=np.nan)
    data_target[~allowed] = np.nan
    return data_target


def add_aeronet_ancillaries(
    data: pd.DataFrame,
    aeronet: pd.DataFrame,
    max_gap_hours: int = 3,
) -> pd.DataFrame:
    if 'timestamp' not in data.columns:
        raise ValueError("Ancillary data must include a 'timestamp' column")

    missing_fields = [
        source_field
        for source_field in ('timestamp', *_AERONET_FIELDS.values())
        if source_field not in aeronet
    ]
    if missing_fields:
        raise ValueError(
            'AERONET data is missing required field(s): '
            + ', '.join(missing_fields)
        )

    result = data.copy()
    target_timestamps = pd.to_datetime(result['timestamp'])
    source_timestamps = pd.to_datetime(aeronet['timestamp'])
    for output_field, source_field in _AERONET_FIELDS.items():
        result[output_field] = mask_interp(
            target_timestamps,
            source_timestamps,
            aeronet[source_field],
            max_gap_hours=max_gap_hours,
        )
    return result
