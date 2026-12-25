"""Tests for collider-energy extraction and conflicting energy statements."""

import unittest

from hep_agent.schemas import EnergyMeaning
from hep_agent.validation.grounding import (
    explicit_energy_statements_conflict,
    extract_explicit_request_facts,
)


class EnergyExtractionTests(unittest.TestCase):
    def test_total_energy_with_consistent_beam_energy(self) -> None:
        facts = extract_explicit_request_facts(
            "Simulate p p > t t~ at 13 TeV proton-proton collisions with "
            "6500 GeV per beam. Generate 100 events."
        )

        self.assertEqual(facts.energy_gev, 13000.0)
        self.assertEqual(
            facts.energy_meaning,
            EnergyMeaning.TOTAL_CENTER_OF_MASS,
        )

    def test_per_beam_energy_alone(self) -> None:
        facts = extract_explicit_request_facts(
            "Generate p p > e+ e- with 7 TeV per beam and 1000 events."
        )

        self.assertEqual(facts.energy_gev, 7000.0)
        self.assertEqual(facts.energy_meaning, EnergyMeaning.PER_BEAM)

    def test_conflicting_total_and_beam_energy(self) -> None:
        text = (
            "Simulate p p > e+ e- at a total centre-of-mass energy of "
            "14 TeV and also with 6500 GeV per beam. Generate 100 events."
        )

        self.assertTrue(explicit_energy_statements_conflict(text))
        self.assertIsNone(extract_explicit_request_facts(text).energy_gev)

    def test_two_different_beam_energies_conflict(self) -> None:
        self.assertTrue(
            explicit_energy_statements_conflict(
                "Simulate p p > e+ e- at 13 TeV with beam energies of "
                "6500 GeV and 4000 GeV. Generate 100 events."
            )
        )

    def test_scan_is_not_a_conflict(self) -> None:
        self.assertFalse(
            explicit_energy_statements_conflict(
                "Scan the collider energy from 1 TeV to 5 TeV in steps of "
                "500 GeV. Generate 100 events per point."
            )
        )

    def test_particle_mass_is_not_a_collider_energy(self) -> None:
        text = (
            "Simulate p p > h at 14 TeV with a 125 GeV Higgs. "
            "Generate 100 events."
        )

        self.assertFalse(explicit_energy_statements_conflict(text))
        self.assertEqual(
            extract_explicit_request_facts(text).energy_gev,
            14000.0,
        )


if __name__ == "__main__":
    unittest.main()
