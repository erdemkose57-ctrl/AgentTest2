"""Headless tests for core material data and simulation rules."""

import random
import unittest
from pathlib import Path

from material_sandbox.materials import Material, load_materials
from material_sandbox.simulation import Cell, MaterialWorld, Particle, SimObject, friction_temperature_rise


DATA_PATH = Path(__file__).parents[1] / "data" / "materials.json"


class MaterialTests(unittest.TestCase):
    """Check loading, input validation, and representative physical rules."""

    def test_material_loader_has_all_specified_records(self):
        catalog = load_materials(DATA_PATH)
        self.assertEqual(len(catalog), 22)
        self.assertEqual(catalog["magnesium_az31"].ignition_temperature_C, 500)
        self.assertIsNone(catalog["water"].impact_threshold_MPa)
        self.assertEqual(len(catalog.by_category()), 5)

    def test_material_density_must_be_positive(self):
        material = load_materials(DATA_PATH)["mild_steel"].to_dict()
        material["density_g_cm3"] = 0
        with self.assertRaises(ValueError):
            Material.from_dict(material)

    def test_friction_heating_uses_work_over_heat_capacity(self):
        rise = friction_temperature_rise(0.5, 100, 2, 1, 1000)
        self.assertAlmostEqual(rise, 0.1)

    def test_melting_and_ignition_thresholds(self):
        catalog = load_materials(DATA_PATH)
        world = MaterialWorld(4, 4, catalog, rng=random.Random(3))
        world.set_cell(1, 1, Cell("lead", temperature_C=326))
        world.add_heat(1, 1, 1_000_000)
        world.step()
        self.assertEqual(world.cells[(1, 1)].state, "melted")
        world.set_cell(2, 2, Cell("magnesium_az31", temperature_C=501))
        before = world.cells[(2, 2)].temperature_C
        world.step()
        self.assertTrue(world.cells[(2, 2)].ignited)
        self.assertGreater(world.cells[(2, 2)].temperature_C, before)

    def test_structure_transform_round_trips_cell_location(self):
        catalog = load_materials(DATA_PATH)
        world = MaterialWorld(4, 4, catalog)
        world.structure_x_mm = 35
        world.structure_y_mm = 18
        world.structure_angle_deg = 90
        x_mm, y_mm = world.structure_to_world(25, 15)
        self.assertEqual(world.world_to_cell(x_mm + 1, y_mm + 1), (2, 1))

    def test_fast_object_cannot_skip_a_cell(self):
        catalog = load_materials(DATA_PATH)
        world = MaterialWorld(4, 4, catalog, rng=random.Random(2))
        world.set_cell(1, 1, Cell("mild_steel"))
        obj = SimObject("aluminum_6061_t6", x_mm=15, y_mm=5, size_mm=5, velocity_y_m_s=20)
        world.objects.append(obj)
        world.step()
        self.assertIn((1, 1), obj.impacted_cells)
        self.assertLess(obj.y_mm, 100)

    def test_hot_debris_can_ignite_a_neighboring_cell(self):
        catalog = load_materials(DATA_PATH)
        world = MaterialWorld(4, 4, catalog, rng=random.Random(4))
        world.set_cell(1, 1, Cell("magnesium_az31", temperature_C=495))
        world.particles.append(
            Particle("debris", 15, 15, 0, 0, 5, 900, "copper", 10)
        )
        world.step()
        self.assertGreater(world.cells[(1, 1)].temperature_C, 500)
        world.step()
        self.assertTrue(world.cells[(1, 1)].ignited)
        before = world.cells[(1, 1)].temperature_C
        world.step()
        self.assertGreater(world.cells[(1, 1)].temperature_C, before)

    def test_brittle_impact_shatters_and_carries_temperature(self):
        catalog = load_materials(DATA_PATH)
        world = MaterialWorld(5, 5, catalog, rng=random.Random(7))
        world.set_cell(2, 2, Cell("soda_lime_glass", temperature_C=425))
        result = world.strike(2, 2, energy_J=100, contact_area_mm2=10, velocity_x_m_s=4)
        chunks = [particle for particle in world.particles if particle.kind == "debris"]
        self.assertEqual(result, "shattered")
        self.assertGreaterEqual(len(chunks), 2)
        self.assertTrue(all(chunk.temperature_C == 425 for chunk in chunks))

    def test_friction_rejects_negative_inputs(self):
        with self.assertRaises(ValueError):
            friction_temperature_rise(-0.2, 10, 1, 1, 100)


if __name__ == "__main__":
    unittest.main()
