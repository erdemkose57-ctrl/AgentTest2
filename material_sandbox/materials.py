"""Material definitions and validated JSON loading."""

from __future__ import annotations

import json
import math
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any


CATEGORIES = ("Metals", "Ceramics and glass", "Composites and fibers", "Polymers", "Other")
FAILURE_MODES = ("ductile", "brittle", "viscoelastic", "fluid")

# ESTIMATE: Impact thresholds are illustrative game rules; the specification does not supply measured values.


@dataclass(slots=True)
class Material:
    """Editable physical reference data for one simulated material."""

    id: str
    name: str
    category: str
    color: str
    density_g_cm3: float
    transition_temperature_C: float
    transition_label: str
    specific_heat_J_kgK: float
    thermal_conductivity_W_mK: float
    failure_mode: str
    ignition_temperature_C: float | None
    impact_threshold_MPa: float | None
    estimated_fields: list[str] = field(default_factory=list)
    special_behaviors: list[dict[str, str]] = field(default_factory=list)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Material":
        """Create a material from a JSON-compatible mapping."""
        try:
            material = cls(**data)
        except (TypeError, ValueError) as exc:
            raise ValueError(f"Invalid material record: {exc}") from exc
        material.validate()
        return material

    def validate(self) -> None:
        """Reject invalid physical values and unsupported classifications."""
        if not self.id.strip() or not self.name.strip():
            raise ValueError("Material id and name must not be empty")
        if self.category not in CATEGORIES:
            raise ValueError(f"Unsupported material category: {self.category}")
        if self.failure_mode not in FAILURE_MODES:
            raise ValueError(f"Unsupported failure mode: {self.failure_mode}")
        if not isinstance(self.color, str) or not re.fullmatch(r"#[0-9a-fA-F]{6}", self.color):
            raise ValueError(f"Invalid hex color for {self.name}")
        numeric_fields = (
            self.density_g_cm3,
            self.transition_temperature_C,
            self.specific_heat_J_kgK,
            self.thermal_conductivity_W_mK,
        )
        if any(isinstance(value, bool) or not isinstance(value, (int, float)) for value in numeric_fields):
            raise ValueError(f"Material values must be numeric for {self.name}")
        if self.density_g_cm3 <= 0:
            raise ValueError(f"Density must be above zero for {self.name}")
        if any(not math.isfinite(value) for value in numeric_fields):
            raise ValueError(f"Material values must be finite for {self.name}")
        if any(value < 0 for value in numeric_fields):
            raise ValueError(f"Material values cannot be negative for {self.name}")
        if self.specific_heat_J_kgK <= 0:
            raise ValueError(f"Specific heat must be above zero for {self.name}")
        if self.thermal_conductivity_W_mK <= 0:
            raise ValueError(f"Thermal conductivity must be above zero for {self.name}")
        for field_name in ("ignition_temperature_C", "impact_threshold_MPa"):
            value = getattr(self, field_name)
            if value is not None:
                if isinstance(value, bool) or not isinstance(value, (int, float)):
                    raise ValueError(f"{field_name} must be numeric for {self.name}")
                if not math.isfinite(value) or value < 0:
                    raise ValueError(f"{field_name} must be finite and non-negative for {self.name}")

    def to_dict(self) -> dict[str, Any]:
        """Return the material as a JSON-serializable mapping."""
        return {
            "id": self.id,
            "name": self.name,
            "category": self.category,
            "color": self.color,
            "density_g_cm3": self.density_g_cm3,
            "transition_temperature_C": self.transition_temperature_C,
            "transition_label": self.transition_label,
            "specific_heat_J_kgK": self.specific_heat_J_kgK,
            "thermal_conductivity_W_mK": self.thermal_conductivity_W_mK,
            "failure_mode": self.failure_mode,
            "ignition_temperature_C": self.ignition_temperature_C,
            "impact_threshold_MPa": self.impact_threshold_MPa,
            "estimated_fields": list(self.estimated_fields),
            "special_behaviors": [dict(item) for item in self.special_behaviors],
        }


class MaterialCatalog:
    """Validated collection of materials with stable ID lookup."""

    def __init__(self, materials: list[Material]) -> None:
        """Index materials and reject duplicate identifiers."""
        self._materials = {material.id: material for material in materials}
        if len(self._materials) != len(materials):
            raise ValueError("Material IDs must be unique")

    def __iter__(self):
        """Iterate through materials in catalog order."""
        return iter(self._materials.values())

    def __len__(self) -> int:
        """Return the number of catalog materials."""
        return len(self._materials)

    def __getitem__(self, material_id: str) -> Material:
        """Retrieve a material by its stable ID."""
        return self._materials[material_id]

    def by_category(self) -> dict[str, list[Material]]:
        """Return materials grouped in the specification's category order."""
        result = {category: [] for category in CATEGORIES}
        for material in self:
            result[material.category].append(material)
        return result

    def save(self, path: str | Path) -> None:
        """Write the full editable catalog to JSON."""
        destination = Path(path)
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_text(
            json.dumps([material.to_dict() for material in self], indent=2, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )


def load_materials(path: str | Path) -> MaterialCatalog:
    """Load and validate material records from a JSON file."""
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(data, list):
        raise ValueError("Material file must contain a JSON list")
    materials = [Material.from_dict(item) for item in data]
    return MaterialCatalog(materials)
