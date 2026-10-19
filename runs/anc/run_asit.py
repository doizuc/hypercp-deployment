from pathlib import Path

import pandas as pd
from tqdm import tqdm

from ancillary_formatter.shared import add_aeronet_ancillaries, raw_coverage_days
from ancillary_formatter.seabass import write
from ancillary_formatter.aeronet import read as aeronet_read

# GPS Location
lat, lon = 41.325017, -70.566667
measurement_height = 23.0
bottom_depth = 12.0
station = 'ASIT'  # ASIT - Aquatic Systems Integration Test

# Input Wind File
root = Path('/Users/nils/Data/VDIUP/ESS/')
path_wind_in = root / 'anc' / station / 'raw_wind'
path_aeronet_in = root / 'anc' / station / 'raw_aeronet'
path_raw = [  # Only needed to get time coverage from the raw files, not used for the actual processing
    root / 'raw' / '001',
    root / 'raw' / '005',
]
path_out = root / 'anc' / station / 'sb'

# Time coverage
dt_array = raw_coverage_days(path_raw)

# Read AERONET data
aeronet = aeronet_read(path_aeronet_in)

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
    filename_in = path_wind_in / f'asit.mininode.Sonic1_{day.strftime("%Y_%j")}.csv'

    if filename_in.exists():
        # for filename_in in tqdm(sorted(glob.glob(os.path.join(path_wind_in, '*.csv')))):
        wind = pd.read_csv(filename_in, skiprows=[1], parse_dates=['timestamp'])
    else:
        tqdm.write(f"No wind file for {day.strftime('%Y-%m-%d')} : {day.strftime('%Y-%j')}. Creating minimal ancillaries.")
        time_array = pd.date_range(start=day, end=day + pd.Timedelta(days=1) - pd.Timedelta(minutes=1), freq='20min')
        n = len(time_array)
        wind = pd.DataFrame({
            'timestamp': time_array,
            'wind_speed_mean': [float('nan')] * n,
            'wind_direction_mean': [float('nan')] * n,
            'temperature_mean': [float('nan')] * n,
        })

    # Write SeaBASS file
    df = add_aeronet_ancillaries(
        pd.DataFrame({
            'timestamp': wind['timestamp'],
            'wind': wind['wind_speed_mean'].to_numpy(),
            'wdir': wind['wind_direction_mean'].to_numpy(),
            'At': wind['temperature_mean'].to_numpy(),
        }),
        aeronet,
    )
    if not write(meta, df, path_out):
        tqdm.write(f"No ancillary data for {day:%Y-%m-%d}; skipping.")
