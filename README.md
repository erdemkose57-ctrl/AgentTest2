# Material Sandbox

A desktop material sandbox in Python 3 and PySide6. Paint a grid from reference
materials, configure an object to drop or throw, then observe simplified
deformation, fracture, heat transfer, melting, ignition, and particles. The
simulation core is plain Python and can be imported without starting Qt.

## Run

```sh
python -m pip install -e '.[test]'
python -m material_sandbox
```

## Workspaces

- **Target:** paint with a resizable brush, line, or square; change cell
  thickness; choose categorized color swatches; undo or redo. Double-click a
  swatch to edit its data and behaviors.
- **Object:** choose a material, size, thickness, drop height or launch speed,
  launch angle, and starting position. Mass is derived from density and
  volume.
- **Simulation:** play, pause, reset, change the 0.05×–1× time scale, and
  reposition or rotate the structure.

Material data is in `data/materials.json`. The data page labels the estimated
impact thresholds with `est.` because the specification did not provide
threshold values. These editable values are illustrative game rules, not
certified material measurements.

## Simulation rules and limits

The headless API is in `material_sandbox.simulation`. Time advances in fixed
0.02 s steps; slow motion scales the simulated step, including particle
motion. Grid cells are 10 mm square by default. Friction work is
`μ × normal force × sliding distance`, divided by heat capacity and mass to
estimate temperature rise. Neighbor conduction uses average conductivity.
Ignition supplies a simple heat-feedback rate and carries heat to adjacent
cells. Phase changes are threshold-based; latent heat, fluid flow, and
temperature-dependent properties are not modeled.

For impacts the model uses `impact proxy (MPa) = impact energy (J) / contact
area (mm²) × 1000`. This is a documented sandbox rule, not a stress solution
or penetration calculation. Brittle cells create temperature-carrying visual
debris particles; ductile and viscoelastic cells deform. Object contact is
cell-center based. There are no explosives, fuzes, penetration, fragment
generation, realistic flames, or graphic effects.

## Tests

```sh
python -m unittest discover -s tests -v
```
