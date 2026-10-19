import tempfile
import unittest
from pathlib import Path

import pandas as pd

from ancillary_formatter.seabass import write


class SeaBASSWriterTests(unittest.TestCase):
    def test_fields_and_units_follow_data_columns(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            output_directory = Path(temporary_directory)
            metadata = {
                'station': 'test',
                'lat': 10.0,
                'lon': 20.0,
                'bottom_depth': 30.0,
                'measurement_height': 5.0,
            }
            data = pd.DataFrame(
                {
                    'timestamp': pd.to_datetime(
                        ['2026-10-19 12:15:00', '2026-10-19 12:30:00']
                    ),
                    'wind': [float('nan'), 3.2],
                    'AOT560': [float('nan'), 0.15],
                }
            )

            self.assertTrue(write(metadata, data, output_directory))

            output_file = next(output_directory.glob('*.sb'))
            contents = output_file.read_text(encoding='utf-8')
            self.assertIn(
                '/fields=year,month,day,hour,minute,second,lat,lon,wind,AOT560\n',
                contents,
            )
            self.assertIn(
                '/units=yyyy,mo,dd,hh,mn,ss,degrees,degrees,m/s,unitless\n',
                contents,
            )
            row = contents.split('/end_header\n', maxsplit=1)[1].strip().split(',')
            self.assertEqual(len(row), 10)
            self.assertEqual(row[-2:], ['3.2', '0.15'])
            self.assertEqual(row[0:6], ['2026', '10', '19', '12', '30', '0'])

    def test_all_missing_values_skip_file_creation(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            output_directory = Path(temporary_directory)
            metadata = {
                'station': 'test',
                'lat': 10.0,
                'lon': 20.0,
                'bottom_depth': 30.0,
                'measurement_height': 5.0,
            }
            data = pd.DataFrame(
                {
                    'timestamp': pd.to_datetime(
                        ['2026-10-19 12:15:00', '2026-10-19 12:30:00']
                    ),
                    'wind': [float('nan'), float('nan')],
                    'AOT560': [float('nan'), float('nan')],
                }
            )

            self.assertFalse(write(metadata, data, output_directory))
            self.assertEqual(list(output_directory.iterdir()), [])

    def test_unknown_data_fields_require_a_unit_definition(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            metadata = {
                'station': 'test',
                'lat': 10.0,
                'lon': 20.0,
                'bottom_depth': 30.0,
                'measurement_height': 5.0,
            }
            data = pd.DataFrame(
                {
                    'timestamp': pd.to_datetime(['2026-10-19 12:30:00']),
                    'humidity': [50.0],
                }
            )

            with self.assertRaisesRegex(ValueError, 'humidity'):
                write(metadata, data, Path(temporary_directory))


if __name__ == '__main__':
    unittest.main()
