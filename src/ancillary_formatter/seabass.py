from pathlib import Path

import pandas as pd


_UNITS = {
    'year': 'yyyy',
    'month': 'mo',
    'day': 'dd',
    'hour': 'hh',
    'minute': 'mn',
    'second': 'ss',
    'lat': 'degrees',
    'lon': 'degrees',
    'wind': 'm/s',
    'wdir': 'degrees',
    'At': 'degreesC',
    'AOT560': 'unitless',
    'angstrom': 'unitless',
    'Oz': 'Dobson',
}


def write(meta: dict, data: pd.DataFrame, path_out: Path, skip_empty: bool = False) -> bool:
    """
    Write a SeaBASS file with the given header and data.

    Parameters
    ----------
    meta : dict
        SeaBASS metadata including station, location, depth, and measurement height.
    data : pandas.DataFrame
        Data to write, including a timestamp column and no lat or lon columns.
    path_out : pathlib.Path
        Directory in which to write the SeaBASS file.

    Returns
    -------
    bool
        Whether a file was written. Rows with no non-missing data values are
        omitted; if all rows are empty, no file is created.
    """

    data = data.copy()
    if 'timestamp' not in data.columns:
        raise ValueError("SeaBASS data must include a 'timestamp' column")

    value_columns = data.columns.drop('timestamp')
    missing_units = [field for field in value_columns if field not in _UNITS]
    if missing_units:
        raise ValueError(f"No SeaBASS units defined for field(s): {', '.join(missing_units)}")

    if skip_empty:
        data = data.loc[data[value_columns].notna().any(axis=1)].copy()
        if data.empty:
            return False

    timestamps = pd.to_datetime(data.pop('timestamp')).reset_index(drop=True)
    data = data.reset_index(drop=True)

    # Output filename
    start_timestamp, end_timestamp = timestamps.min(), timestamps.max()
    start_date = start_timestamp.strftime('%Y%m%d')
    end_date = end_timestamp.strftime('%Y%m%d')
    start_time = start_timestamp.strftime('%H:%M:%S') + '[GMT]'
    end_time = end_timestamp.strftime('%H:%M:%S') + '[GMT]'
    filename_out = path_out / f"PVST_VDIUP_{meta['station']}_Ancillary_{start_date}.sb"

    data = pd.concat(
        [
            pd.DataFrame(
                {
                    'year': timestamps.dt.year,
                    'month': timestamps.dt.month,
                    'day': timestamps.dt.day,
                    'hour': timestamps.dt.hour,
                    'minute': timestamps.dt.minute,
                    'second': timestamps.dt.second,
                    'lat': [meta['lat']] * len(data),
                    'lon': [meta['lon']] * len(data),
                }
            ),
            data,
        ],
        axis=1,
    )
    fields = list(data.columns)
    units = [_UNITS[field] for field in fields]

    # SeaBASS Header
    header = \
f"""/begin_header
/investigators=Nils_Haentjens
/affiliations=University_of_Maine
/contact=nils.haentjens@maine.edu
/experiment=PVST_VDIUP
/cruise={meta['station']}
/station={meta['station']}
/data_file_name={filename_out.name}
/documents=NA
/calibration_files=NA
/data_type=above_water
/data_status=preliminary
/start_date={start_date}
/end_date={end_date}
/start_time={start_time}
/end_time={end_time}
/north_latitude={meta['lat']}[DEG]
/south_latitude={meta['lat']}[DEG]
/east_longitude={meta['lon']}[DEG]
/west_longitude={meta['lon']}[DEG]
/water_depth={meta['bottom_depth']}
/measurement_depth=0
! measurement_height={meta['measurement_height']}[m]
/missing=-9999
/delimiter=comma
/fields={','.join(fields)}
/units={','.join(units)}
/end_header
"""

    with open(filename_out, 'w') as f:
        f.write(header)
        data.to_csv(f, index=False, header=False, na_rep='-9999') #, float_format='%.6f'
    return True