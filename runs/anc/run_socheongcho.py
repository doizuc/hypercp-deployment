from pathlib import Path

import pandas as pd
from tqdm import tqdm

from ancillary_formatter.shared import (
    add_aeronet_ancillaries,
    raw_coverage_bounds,
)
from ancillary_formatter.seabass import write
from ancillary_formatter.aeronet import read as aeronet_read


# GPS Location
lat, lon = 37.42313, 124.73788
measurement_height = 42.3
bottom_depth = 50
station = 'Socheongcho'

# Input Raw Ancillary Files
root = Path('/Users/nils/Data/VDIUP/ESS/')
path_wind_in = root / 'anc' / station / 'raw_wind'
path_aeronet_in = root / 'anc' / station / 'raw_aeronet'
path_raw = [  # Only needed to get time coverage from the raw files, not used for the actual processing
    root / 'raw' / '002',
]
path_out = root / 'anc' / station / 'sb'

# Time coverage
dt_start, dt_end = raw_coverage_bounds(path_raw)
dt_array = pd.date_range(start=dt_start, end=dt_end, freq='1D')

# Read AERONET data
aeronet = aeronet_read(path_aeronet_in)

# Read wind data (assumes 30 min averages)
wind = []
for f in path_wind_in.iterdir():
    if not (f.is_file() and f.name.endswith('.csv')):
        continue
    df = pd.read_csv(f, parse_dates=[0])
    df.rename(columns={'Time': 'timestamp', df.columns[1]: 'wind_speed'}, inplace=True)
    wind.append(df)
wind = pd.concat(wind).sort_values('timestamp').reset_index(drop=True)

# Create complete matrix
df = pd.DataFrame({'timestamp': pd.date_range(start=dt_start, end=dt_end, freq='30min'),
                   'wind_speed': float('nan')})
df = pd.concat([df.set_index('timestamp'), wind.set_index('timestamp')], axis=0)
df = df[~df.index.duplicated(keep='last')].reset_index()

# Create files by day
meta = {
    'station': station,
    'lat': lat,
    'lon': lon,
    'bottom_depth': bottom_depth,
    'measurement_height': measurement_height
}
path_out.mkdir(parents=True, exist_ok=True)
for day in tqdm(dt_array):
    sub_df = df.loc[(df['timestamp'] >= day) & (df['timestamp'] < day + pd.Timedelta(days=1))]
    # Write SeaBASS file
    sb = add_aeronet_ancillaries(
        pd.DataFrame({
            'timestamp': sub_df['timestamp'],
            'wind': sub_df['wind_speed'].to_numpy(),
        }),
        aeronet,
    )
    if not write(meta, sb, path_out):
        tqdm.write(f"No ancillary data for {day:%Y-%m-%d}; skipping.")
