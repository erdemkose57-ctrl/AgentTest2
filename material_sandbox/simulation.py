"""Headless material simulation with a documented, fixed integration step."""

from __future__ import annotations

import math
import random
from dataclasses import dataclass, field

from .materials import Material, MaterialCatalog


FIXED_TIME_STEP_S = 0.02
CELL_SIZE_MM = 10.0
GRAVITY_M_S2 = 9.81


@dataclass
class Cell:
    """One painted or detached material cell."""

    material_id: str
    thickness_mm: float = 10.0
    temperature_C: float = 20.0
    state: str = "solid"
    ignited: bool = False
    deformation: float = 0.0
    velocity_x_m_s: float = 0.0
    velocity_y_m_s: float = 0.0


@dataclass
class SimObject:
    """A simple thrown or dropped object, without penetration mechanics."""

    material_id: str
    x_mm: float
    y_mm: float
    size_mm: float = 20.0
    thickness_mm: float = 10.0
    temperature_C: float = 20.0
    velocity_x_m_s: float = 0.0
    velocity_y_m_s: float = 0.0
    impacted_cells: set[tuple[int, int]] = field(default_factory=set)

    def mass_kg(self, material: Material) -> float:
        """Calculate mass from density and a cube-equivalent object volume."""
        volume_m3 = (self.size_mm / 1000.0) ** 2 * (self.thickness_mm / 1000.0)
        return material.density_g_cm3 * 1000.0 * volume_m3


@dataclass
class Particle:
    """A lightweight visual particle such as dust, smoke, sparks, or debris."""

    kind: str
    x_mm: float
    y_mm: float
    velocity_x_m_s: float
    velocity_y_m_s: float
    lifetime_s: float
    temperature_C: float = 20.0
    material_id: str | None = None
    size_mm: float = 2.0
    rotation_deg: float = 0.0
    angular_velocity_deg_s: float = 0.0


class MaterialWorld:
    """Grid, objects, and thermal/mechanical state independent of Qt."""

    def __init__(
        self,
        width: int,
        height: int,
        catalog: MaterialCatalog,
        *,
        rng: random.Random | None = None,
    ) -> None:
        """Create an empty world with deterministic injectable randomness."""
        if width <= 0 or height <= 0:
            raise ValueError("World dimensions must be positive")
        self.width = width
        self.height = height
        self.catalog = catalog
        self.cells: dict[tuple[int, int], Cell] = {}
        self.objects: list[SimObject] = []
        self.particles: list[Particle] = []
        self.elapsed_s = 0.0
        self.rng = rng or random.Random()
        self.structure_x_mm = 0.0
        self.structure_y_mm = 0.0
        self.structure_angle_deg = 0.0

    def set_cell(self, x: int, y: int, cell: Cell | None) -> None:
        """Set a cell, removing it when passed None; out-of-grid cells are ignored."""
        if 0 <= x < self.width and 0 <= y < self.height:
            if cell is None:
                self.cells.pop((x, y), None)
            else:
                self.catalog[cell.material_id]
                self.cells[(x, y)] = cell

    def add_heat(self, x: int, y: int, energy_J: float) -> None:
        """Apply heat to one cell, converting energy to a temperature rise."""
        cell = self.cells.get((x, y))
        if cell is None or energy_J == 0:
            return
        material = self.catalog[cell.material_id]
        cell.temperature_C += energy_J / (self._mass_kg(cell, material) * material.specific_heat_J_kgK)

    def apply_friction(self, x: int, y: int, friction_coefficient: float, normal_force_N: float, sliding_distance_m: float) -> float:
        """Heat a cell by friction work and return the resulting temperature rise."""
        cell = self.cells.get((x, y))
        if cell is None:
            return 0.0
        material = self.catalog[cell.material_id]
        rise = friction_temperature_rise(
            friction_coefficient, normal_force_N, sliding_distance_m,
            self._mass_kg(cell, material), material.specific_heat_J_kgK,
        )
        cell.temperature_C += rise
        return rise

    def strike(
        self,
        x: int,
        y: int,
        energy_J: float,
        contact_area_mm2: float,
        velocity_x_m_s: float = 0.0,
        velocity_y_m_s: float = 0.0,
    ) -> str:
        """Apply the documented impact proxy; this never models penetration."""
        cell = self.cells.get((x, y))
        if cell is None:
            return "miss"
        material = self.catalog[cell.material_id]
        if material.failure_mode == "fluid":
            self._emit("splash", x, y, cell.temperature_C, material.id, 5)
            return "splash"
        if material.impact_threshold_MPa is None:
            return "no_strength"
        if not math.isfinite(energy_J) or not math.isfinite(contact_area_mm2):
            raise ValueError("Impact energy and area must be finite")
        if contact_area_mm2 <= 0 or energy_J < 0:
            raise ValueError("Impact energy must be non-negative and area must be positive")
        # J / mm² is converted to MPa; this is a game rule, not a stress solution.
        impact_proxy_MPa = energy_J / contact_area_mm2 * 1000.0
        if not math.isfinite(impact_proxy_MPa):
            raise ValueError("Impact proxy must be finite")
        threshold = max(material.impact_threshold_MPa, 1e-9)
        if impact_proxy_MPa <= threshold:
            if material.failure_mode == "ductile":
                cell.deformation += min(0.35, impact_proxy_MPa / threshold * 0.08)
                return "dent"
            if material.failure_mode == "viscoelastic":
                cell.deformation += min(0.2, impact_proxy_MPa / threshold * 0.05)
                return "stretch"
            return "intact"
        impact_ratio = min(100.0, impact_proxy_MPa / threshold)
        if material.failure_mode == "brittle":
            self._shatter(x, y, cell, material, impact_ratio, velocity_x_m_s, velocity_y_m_s)
            return "shattered"
        cell.deformation += min(0.65, (impact_ratio - 1.0) * 0.05)
        self.add_heat(x, y, energy_J * 0.03)
        if material.failure_mode == "viscoelastic":
            cell.deformation *= 0.65
            return "rebound"
        return "deformed"

    def step(self, dt: float = FIXED_TIME_STEP_S) -> None:
        """Advance thermal state, objects, and visual particles by a fixed step."""
        if not math.isfinite(dt) or dt <= 0:
            raise ValueError("Time step must be positive")
        self._conduct_heat(dt)
        self._advance_thermal_states(dt)
        self._advance_objects(dt)
        self._advance_particles(dt)
        self.elapsed_s += dt

    def structure_to_world(self, x_mm: float, y_mm: float) -> tuple[float, float]:
        """Transform structure-local millimeters into world coordinates."""
        angle = math.radians(self.structure_angle_deg)
        return (
            x_mm * math.cos(angle) - y_mm * math.sin(angle) + self.structure_x_mm,
            x_mm * math.sin(angle) + y_mm * math.cos(angle) + self.structure_y_mm,
        )

    def world_to_cell(self, x_mm: float, y_mm: float) -> tuple[int, int]:
        """Map world coordinates to the corresponding structure-local grid cell."""
        x = x_mm - self.structure_x_mm
        y = y_mm - self.structure_y_mm
        angle = math.radians(-self.structure_angle_deg)
        local_x = x * math.cos(angle) - y * math.sin(angle)
        local_y = x * math.sin(angle) + y * math.cos(angle)
        return int(local_x // CELL_SIZE_MM), int(local_y // CELL_SIZE_MM)

    def _mass_kg(self, cell: Cell, material: Material) -> float:
        volume_m3 = (CELL_SIZE_MM / 1000.0) ** 2 * (cell.thickness_mm / 1000.0)
        return max(1e-9, material.density_g_cm3 * 1000.0 * volume_m3)

    def _conduct_heat(self, dt: float) -> None:
        changes: dict[tuple[int, int], float] = {}
        for (x, y), cell in self.cells.items():
            material = self.catalog[cell.material_id]
            for neighbor_pos in ((x + 1, y), (x, y + 1)):
                neighbor = self.cells.get(neighbor_pos)
                if neighbor is None:
                    continue
                other_material = self.catalog[neighbor.material_id]
                conductivity = (material.thermal_conductivity_W_mK + other_material.thermal_conductivity_W_mK) / 2
                area_m2 = CELL_SIZE_MM * min(cell.thickness_mm, neighbor.thickness_mm) / 1_000_000
                distance_m = CELL_SIZE_MM / 1000
                power_W = conductivity * area_m2 / distance_m * (neighbor.temperature_C - cell.temperature_C)
                energy = power_W * dt
                changes[(x, y)] = changes.get((x, y), 0.0) + energy
                changes[neighbor_pos] = changes.get(neighbor_pos, 0.0) - energy
        for position, energy in changes.items():
            self.add_heat(*position, energy)

    def _advance_thermal_states(self, dt: float) -> None:
        for (x, y), cell in list(self.cells.items()):
            material = self.catalog[cell.material_id]
            temperature = cell.temperature_C
            if temperature >= material.transition_temperature_C:
                previous_state = cell.state
                if material.id == "ice":
                    cell.state = "melted"
                elif material.id == "water":
                    cell.state = "boiling"
                    self._emit("smoke", x, y, temperature, material.id, 2)
                elif "char" in material.transition_label.lower():
                    cell.state = "charred"
                elif "decomp" in material.transition_label.lower():
                    cell.state = "decomposed"
                    self._emit("smoke", x, y, temperature, material.id, 1)
                elif "sublim" in material.transition_label.lower():
                    cell.state = "sublimed"
                elif "boil" in material.transition_label.lower():
                    cell.state = "boiling"
                else:
                    cell.state = "melted"
                if cell.state != previous_state and material.id == "uhmwpe":
                    self._emit("smoke", x, y, temperature, material.id, 2)
            ignition = material.ignition_temperature_C
            if ignition is not None and temperature >= ignition:
                cell.ignited = True
            if cell.ignited:
                rate = 140.0 if material.id == "magnesium_az31" else 45.0
                if material.id == "magnesium_az31" and any(
                    self.catalog[near.material_id].id in ("water", "ice")
                    for nx, ny in ((x - 1, y), (x + 1, y), (x, y - 1), (x, y + 1))
                    if (near := self.cells.get((nx, ny))) is not None
                ):
                    rate *= 1.7
                cell.temperature_C += rate * dt
                self._emit("sparks" if material.id == "magnesium_az31" else "smoke", x, y, cell.temperature_C, material.id, 1)
                for nx, ny in ((x - 1, y), (x + 1, y), (x, y - 1), (x, y + 1)):
                    self.add_heat(nx, ny, 2.0 * dt)
            if material.id == "water" and temperature > 100:
                self._emit("splash", x, y, temperature, material.id, 1)

    def _advance_objects(self, dt: float) -> None:
        for obj in self.objects:
            previous_x, previous_y = obj.x_mm, obj.y_mm
            obj.velocity_y_m_s += GRAVITY_M_S2 * dt
            obj.x_mm += obj.velocity_x_m_s * 1000 * dt
            obj.y_mm += obj.velocity_y_m_s * 1000 * dt
            travel_mm = math.hypot(obj.x_mm - previous_x, obj.y_mm - previous_y)
            samples = max(1, math.ceil(travel_mm / (CELL_SIZE_MM * 0.5)))
            obj_material = self.catalog[obj.material_id]
            mass = obj.mass_kg(obj_material)
            contact_area_mm2 = max(1.0, math.pi * (obj.size_mm / 2) ** 2)
            visited: set[tuple[int, int]] = set()
            stopped = False
            for sample in range(samples + 1):
                fraction = sample / samples
                x, y = self.world_to_cell(
                    previous_x + (obj.x_mm - previous_x) * fraction,
                    previous_y + (obj.y_mm - previous_y) * fraction,
                )
                if (x, y) in visited:
                    continue
                visited.add((x, y))
                cell = self.cells.get((x, y))
                if cell is None:
                    continue
                if (x, y) not in obj.impacted_cells:
                    obj.impacted_cells.add((x, y))
                    impact_energy = 0.5 * mass * (obj.velocity_x_m_s**2 + obj.velocity_y_m_s**2)
                    result = self.strike(x, y, impact_energy, contact_area_mm2, obj.velocity_x_m_s, obj.velocity_y_m_s)
                    if result not in ("shattered", "splash", "no_strength"):
                        obj.x_mm, obj.y_mm = previous_x, previous_y
                        obj.velocity_x_m_s *= 0.65
                        obj.velocity_y_m_s = -abs(obj.velocity_y_m_s) * 0.15
                        stopped = True
                sliding_distance_m = math.hypot(obj.velocity_x_m_s, obj.velocity_y_m_s) * dt
                if sliding_distance_m:
                    friction_work_J = 0.35 * mass * GRAVITY_M_S2 * sliding_distance_m
                    obj.temperature_C += friction_work_J / (mass * obj_material.specific_heat_J_kgK)
                    self.apply_friction(x, y, 0.35, mass * GRAVITY_M_S2, sliding_distance_m)
                if stopped:
                    break

    def _advance_particles(self, dt: float) -> None:
        for particle in self.particles:
            particle.velocity_y_m_s += (GRAVITY_M_S2 * 0.35 if particle.kind in ("dust", "debris") else -0.3) * dt
            particle.x_mm += particle.velocity_x_m_s * 1000 * dt
            particle.y_mm += particle.velocity_y_m_s * 1000 * dt
            particle.rotation_deg += particle.angular_velocity_deg_s * dt
            if particle.kind == "debris":
                self._exchange_particle_heat(particle, dt)
            particle.lifetime_s -= dt
        self.particles[:] = [particle for particle in self.particles if particle.lifetime_s > 0]

    def _exchange_particle_heat(self, particle: Particle, dt: float) -> None:
        if particle.material_id is None:
            return
        x, y = self.world_to_cell(particle.x_mm, particle.y_mm)
        cell = self.cells.get((x, y))
        if cell is None:
            return
        fragment_material = self.catalog[particle.material_id]
        cell_material = self.catalog[cell.material_id]
        fragment_mass = max(
            1e-9,
            fragment_material.density_g_cm3 * 1000 * (particle.size_mm / 1000) ** 3,
        )
        fragment_capacity = fragment_mass * fragment_material.specific_heat_J_kgK
        cell_capacity = self._mass_kg(cell, cell_material) * cell_material.specific_heat_J_kgK
        temperature_difference = particle.temperature_C - cell.temperature_C
        if temperature_difference == 0:
            return
        area_m2 = (particle.size_mm / 1000) ** 2
        distance_m = max(CELL_SIZE_MM / 2000, 0.0001)
        conductivity = (fragment_material.thermal_conductivity_W_mK + cell_material.thermal_conductivity_W_mK) / 2
        requested_energy = conductivity * area_m2 / distance_m * temperature_difference * dt
        equilibrium_energy = abs(temperature_difference) / (1 / fragment_capacity + 1 / cell_capacity)
        energy = math.copysign(min(abs(requested_energy), equilibrium_energy), temperature_difference)
        self.add_heat(x, y, energy)
        particle.temperature_C -= energy / fragment_capacity

    def _shatter(
        self,
        x: int,
        y: int,
        cell: Cell,
        material: Material,
        ratio: float,
        vx: float,
        vy: float,
    ) -> None:
        self.cells.pop((x, y), None)
        fracture_factor = max(0.65, min(1.4, 1.25 - material.density_g_cm3 / 35))
        chunks = min(9, max(2, 2 + int((ratio - 1.0) * 1.5 * fracture_factor)))
        center_x, center_y = self.structure_to_world((x + 0.5) * CELL_SIZE_MM, (y + 0.5) * CELL_SIZE_MM)
        for index in range(chunks):
            angle = 2 * math.pi * index / chunks + self.rng.uniform(-0.2, 0.2)
            speed = math.hypot(vx, vy) * self.rng.uniform(0.35, 0.75) + self.rng.uniform(0.1, 0.8)
            self.particles.append(
                Particle(
                    kind="debris",
                    x_mm=center_x + math.cos(angle) * CELL_SIZE_MM * 0.25,
                    y_mm=center_y + math.sin(angle) * CELL_SIZE_MM * 0.25,
                    velocity_x_m_s=vx / chunks + math.cos(angle) * speed,
                    velocity_y_m_s=vy / chunks + math.sin(angle) * speed - 0.4,
                    lifetime_s=8.0,
                    temperature_C=cell.temperature_C,
                    material_id=material.id,
                    size_mm=max(1.0, CELL_SIZE_MM / math.sqrt(chunks * fracture_factor)),
                    rotation_deg=self.rng.uniform(0, 360),
                    angular_velocity_deg_s=self.rng.uniform(-360, 360),
                )
            )
        self._emit("dust", x, y, cell.temperature_C, material.id, max(1, int(chunks * 0.15)))

    def _emit(self, kind: str, x: int, y: int, temperature: float, material_id: str, count: int) -> None:
        center_x, center_y = self.structure_to_world((x + 0.5) * CELL_SIZE_MM, (y + 0.5) * CELL_SIZE_MM)
        for _ in range(count):
            self.particles.append(
                Particle(
                    kind=kind,
                    x_mm=center_x,
                    y_mm=center_y,
                    velocity_x_m_s=self.rng.uniform(-0.7, 0.7),
                    velocity_y_m_s=self.rng.uniform(-0.8, 0.1),
                    lifetime_s=self.rng.uniform(0.8, 3.0),
                    temperature_C=temperature,
                    material_id=material_id,
                    size_mm=self.rng.uniform(1.0, 3.0),
                )
            )


def friction_temperature_rise(
    friction_coefficient: float,
    normal_force_N: float,
    sliding_distance_m: float,
    mass_kg: float,
    specific_heat_J_kgK: float,
    heat_fraction: float = 1.0,
) -> float:
    """Estimate temperature rise from friction work using Q=μNs and ΔT=Q/(mc)."""
    inputs = (friction_coefficient, normal_force_N, sliding_distance_m, mass_kg, specific_heat_J_kgK, heat_fraction)
    if any(not math.isfinite(value) for value in inputs):
        raise ValueError("Friction inputs must be finite")
    if min(friction_coefficient, normal_force_N, sliding_distance_m, heat_fraction) < 0:
        raise ValueError("Friction inputs and heat fraction must not be negative")
    if mass_kg <= 0 or specific_heat_J_kgK <= 0:
        raise ValueError("Mass and specific heat must be above zero")
    return friction_coefficient * normal_force_N * sliding_distance_m * heat_fraction / (mass_kg * specific_heat_J_kgK)


def heat_color(temperature_C: float, base_color: str = "#282828") -> str:
    """Return a dark-red to white-hot heat-ramp color."""
    stops = [(100, (85, 8, 12)), (350, (210, 35, 10)), (700, (255, 130, 20)), (1200, (255, 240, 160)), (1800, (255, 255, 255))]
    if temperature_C < 100:
        return base_color
    for (low_t, low), (high_t, high) in zip(stops, stops[1:]):
        if temperature_C <= high_t:
            ratio = max(0.0, min(1.0, (temperature_C - low_t) / (high_t - low_t)))
            rgb = tuple(round(a + (b - a) * ratio) for a, b in zip(low, high))
            return "#{:02x}{:02x}{:02x}".format(*rgb)
    return "#ffffff"
