from pathlib import Path

import pandas as pd
from tqdm import tqdm

from ancillary_formatter.aeronet import read as aeronet_read
from ancillary_formatter.seabass import write
from ancillary_formatter.shared import add_aeronet_ancillaries, raw_coverage_days

# Location
lat, lon = 45.314279, 12.508317
measurement_height = 20.5
bottom_depth = 16
station = 'AAOT'  # Acqua Alta Oceanographic Tower

# Input files
root = Path('/Users/nils/Data/VDIUP/ESS/')
path_aeronet_in = root / 'anc' / station / 'raw_aeronet'
path_raw = [
    root / 'raw' / '006',
]
path_out = root / 'anc' / station / 'sb'

days = raw_coverage_days(path_raw)
aeronet = aeronet_read(path_aeronet_in)

meta = {
    'station': station,
    'lat': lat,
    'lon': lon,
    'bottom_depth': bottom_depth,
    'measurement_height': measurement_height,
}

path_out.mkdir(parents=True, exist_ok=True)
for day in tqdm(days):
    timestamps = pd.date_range(
        start=day,
        end=day + pd.Timedelta(days=1),
        freq='15min',
        inclusive='left',
    )
    ancillary = add_aeronet_ancillaries(
        pd.DataFrame({'timestamp': timestamps}),
        aeronet,
    )
    if not write(meta, ancillary, path_out):
        tqdm.write(f'No AERONET data for {day:%Y-%m-%d}; skipping.')
