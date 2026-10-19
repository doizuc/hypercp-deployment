import tempfile
import unittest
from pathlib import Path

import numpy as np
import pandas as pd

from ancillary_formatter.shared import (
    add_aeronet_ancillaries,
    raw_coverage_bounds,
    raw_coverage_days,
)


class AncillaryFormatterTests(unittest.TestCase):
    def test_raw_coverage_days_span_all_input_directories(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            first_directory = root / 'first'
            second_directory = root / 'second'
            first_directory.mkdir()
            second_directory.mkdir()
            (first_directory / 'SAM8834_20260418_010000.mlb.xz').touch()
            (second_directory / 'SAM8834_20260416_230000.mlb.xz').touch()

            days = raw_coverage_days([first_directory, second_directory])

            self.assertEqual(
                days.tolist(),
                list(pd.date_range('2026-04-16', '2026-04-18', freq='D')),
            )
            self.assertEqual(
                raw_coverage_bounds([first_directory, second_directory]),
                (
                    pd.Timestamp('2026-04-16').to_pydatetime(),
                    pd.Timestamp('2026-04-18 02:00:00').to_pydatetime(),
                ),
            )

    def test_add_aeronet_ancillaries_interpolates_the_standard_fields(self):
        aeronet = pd.DataFrame(
            {
                'timestamp': pd.to_datetime(
                    ['2026-04-16 10:00:00', '2026-04-16 11:00:00']
                ),
                'AOD_560nm': [0.2, 0.4],
                '440-870_Angstrom_Exponent': [1.0, 3.0],
                'Ozone(Dobson)': [300.0, 320.0],
            }
        )
        data = pd.DataFrame(
            {
                'timestamp': pd.to_datetime(
                    ['2026-04-16 10:30:00', '2026-04-16 12:00:00']
                ),
                'wind': [2.0, 4.0],
            }
        )

        result = add_aeronet_ancillaries(data, aeronet)

        self.assertEqual(result['wind'].tolist(), [2.0, 4.0])
        self.assertAlmostEqual(result.loc[0, 'AOT560'], 0.3)
        self.assertAlmostEqual(result.loc[0, 'angstrom'], 2.0)
        self.assertAlmostEqual(result.loc[0, 'Oz'], 310.0)
        self.assertTrue(np.isnan(result.loc[1, 'AOT560']))
        self.assertEqual(list(data.columns), ['timestamp', 'wind'])


if __name__ == '__main__':
    unittest.main()
