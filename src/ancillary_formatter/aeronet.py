from pathlib import Path

import pandas as pd


def read(path_to_data: Path) -> pd.DataFrame:
    aeronet = []
    for f in path_to_data.iterdir():
        if not (f.is_file() and f.name.endswith('.lev15')):
            continue
        df = pd.read_csv(f, skiprows=6, na_values='-999.000000')
        # parse_dates={'timestamp': [0, 1]}, date_format='%d:%m:%Y %H:%M:%S')  # Pandas 2.x
        # parse_dates={'timestamp': [0, 1]}, date_parser=lambda x: pd.to_datetime(str(x), format='%d:%m:%Y %H:%M:%S'))  # Pandas 1.5
        # Handle dates
        df.insert(0, 'timestamp', pd.to_datetime(df.iloc[:, 0] + ' ' + df.iloc[:, 1], format='%d:%m:%Y %H:%M:%S'))
        df.drop(columns=df.columns[1:3], inplace=True)
        # Drop all nans
        df.dropna(axis=1, how='all', inplace=True)
        aeronet.append(df)
    return pd.concat(aeronet).sort_values('timestamp').reset_index(drop=True)
