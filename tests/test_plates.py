from unittest import TestCase

from app.plates import display_plate, is_plausible_plate, normalize_plate


class PlateUtilitiesTest(TestCase):
    def test_normalize_plate(self) -> None:
        self.assertEqual(normalize_plate("38A-352.10"), "38A35210")

    def test_vietnam_car_display(self) -> None:
        self.assertEqual(display_plate("38A35210"), "38A-352.10")

    def test_vietnam_motorbike_display(self) -> None:
        self.assertEqual(display_plate("38P157793"), "38-P1 577.93")

    def test_plausibility(self) -> None:
        self.assertTrue(is_plausible_plate("38A35210"))
        self.assertFalse(is_plausible_plate("1234"))
        self.assertFalse(is_plausible_plate("ABCDEFG"))

