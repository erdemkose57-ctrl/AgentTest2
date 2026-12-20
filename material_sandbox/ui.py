"""PySide6 desktop interface for painting and observing material simulations."""

from __future__ import annotations

import copy
import math
from pathlib import Path

from PySide6.QtCore import QPointF, QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QPainter, QPen, QPolygonF
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QMessageBox,
    QPushButton,
    QSlider,
    QTabWidget,
    QVBoxLayout,
    QWidget,
    QScrollArea,
    QGroupBox,
    QRadioButton,
    QLineEdit,
    QTextEdit,
)

from .materials import CATEGORIES, Material, MaterialCatalog
from .simulation import CELL_SIZE_MM, FIXED_TIME_STEP_S, Cell, MaterialWorld, SimObject, heat_color


ROOT = Path(__file__).resolve().parent.parent
MATERIALS_PATH = ROOT / "data" / "materials.json"


class PainterCanvas(QWidget):
    """Interactive grid painter with brush, line, square, and snapshot history."""

    def __init__(self, parent: QWidget | None = None) -> None:
        """Create an empty 64-by-40 cell canvas."""
        super().__init__(parent)
        self.columns, self.rows = 64, 40
        self.setMinimumSize(640, 400)
        self.setMouseTracking(True)
        self.cells: dict[tuple[int, int], Cell] = {}
        self.material_id = "mild_steel"
        self.thickness_mm = 10.0
        self.tool = "brush"
        self.brush_size = 3
        self._start: tuple[int, int] | None = None
        self._last: tuple[int, int] | None = None
        self._undo: list[dict[tuple[int, int], Cell]] = []
        self._redo: list[dict[tuple[int, int], Cell]] = []
        self.catalog: MaterialCatalog | None = None

    def set_catalog(self, catalog: MaterialCatalog) -> None:
        """Provide material colors for canvas rendering."""
        self.catalog = catalog
        self.update()

    def set_tool(self, tool: str) -> None:
        """Select brush, line, or square drawing mode."""
        self.tool = tool

    def set_brush_size(self, size: int) -> None:
        """Set the brush diameter in grid cells."""
        self.brush_size = max(1, size)

    def undo(self) -> None:
        """Restore the preceding canvas state when one exists."""
        if self._undo:
            self._redo.append(copy.deepcopy(self.cells))
            self.cells = self._undo.pop()
            self.update()

    def redo(self) -> None:
        """Restore the next canvas state when one exists."""
        if self._redo:
            self._undo.append(copy.deepcopy(self.cells))
            self.cells = self._redo.pop()
            self.update()

    def mousePressEvent(self, event) -> None:  # noqa: N802
        """Begin a drawing gesture on left-button press."""
        if event.button() != Qt.MouseButton.LeftButton:
            return
        self._undo.append(copy.deepcopy(self.cells))
        self._redo.clear()
        self._start = self._cell_at(event.position())
        self._last = self._start
        if self.tool == "brush":
            self._paint_brush(*self._start)
        self.update()

    def mouseMoveEvent(self, event) -> None:  # noqa: N802
        """Paint continuous brush strokes while dragging."""
        position = self._cell_at(event.position())
        if event.buttons() & Qt.MouseButton.LeftButton and position != self._last:
            if self.tool == "brush":
                self._paint_segment(self._last, position)
            self._last = position
            self.update()

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        """Commit a line or square gesture on release."""
        if self._start is None or event.button() != Qt.MouseButton.LeftButton:
            return
        end = self._cell_at(event.position())
        if self.tool == "line":
            for x, y in _bresenham(self._start, end):
                self._paint_brush(x, y)
        elif self.tool == "square":
            x0, x1 = sorted((self._start[0], end[0]))
            y0, y1 = sorted((self._start[1], end[1]))
            for y in range(y0, y1 + 1):
                for x in range(x0, x1 + 1):
                    self._set_cell(x, y)
        self._start = None
        self._last = None
        self.update()

    def wheelEvent(self, event) -> None:  # noqa: N802
        """Resize the brush with the mouse wheel."""
        delta = 1 if event.angleDelta().y() > 0 else -1
        self.set_brush_size(max(1, min(30, self.brush_size + delta)))
        self.window().brush_slider.setValue(self.brush_size)

    def paintEvent(self, event) -> None:  # noqa: N802
        """Draw material colors and a fine grid without text labels."""
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor("#171b20"))
        cell_width = self.width() / self.columns
        cell_height = self.height() / self.rows
        for (x, y), cell in self.cells.items():
            color = QColor(self.catalog[cell.material_id].color if self.catalog else "#888888")
            painter.fillRect(x * cell_width, y * cell_height, cell_width + 0.4, cell_height + 0.4, color)
        painter.setPen(QPen(QColor("#30363c"), 0.5))
        for x in range(self.columns + 1):
            painter.drawLine(round(x * cell_width), 0, round(x * cell_width), self.height())
        for y in range(self.rows + 1):
            painter.drawLine(0, round(y * cell_height), self.width(), round(y * cell_height))

    def _cell_at(self, position: QPointF) -> tuple[int, int]:
        return (
            max(0, min(self.columns - 1, int(position.x() / max(1, self.width()) * self.columns))),
            max(0, min(self.rows - 1, int(position.y() / max(1, self.height()) * self.rows))),
        )

    def _set_cell(self, x: int, y: int) -> None:
        if 0 <= x < self.columns and 0 <= y < self.rows:
            self.cells[(x, y)] = Cell(self.material_id, self.thickness_mm)

    def _paint_brush(self, x: int, y: int) -> None:
        radius = self.brush_size // 2
        for by in range(y - radius, y - radius + self.brush_size):
            for bx in range(x - radius, x - radius + self.brush_size):
                self._set_cell(bx, by)

    def _paint_segment(self, start: tuple[int, int], end: tuple[int, int]) -> None:
        for x, y in _bresenham(start, end):
            self._paint_brush(x, y)


class SimulationCanvas(QWidget):
    """Render a simulation grid, temperature, detached chunks, and subtle effects."""

    def __init__(self, parent: QWidget | None = None) -> None:
        """Create a canvas for a world snapshot."""
        super().__init__(parent)
        self.world: MaterialWorld | None = None
        self.setMinimumSize(640, 400)

    def paintEvent(self, event) -> None:  # noqa: N802
        """Draw transformed structure cells, objects, and fading particles."""
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor("#15191e"))
        if self.world is None:
            return
        cw, ch = self.width() / self.world.width, self.height() / self.world.height
        for (x, y), cell in self.world.cells.items():
            material = self.world.catalog[cell.material_id]
            color = QColor(heat_color(cell.temperature_C, material.color))
            if cell.state in ("charred", "decomposed"):
                color = QColor("#25211f")
            elif cell.state == "melted":
                color = QColor("#e78245")
            elif cell.state == "boiling":
                color = QColor("#80c6e2")
            elif cell.state == "sublimed":
                color = QColor("#d8c6ae")
            points = []
            for px, py in (
                (x * CELL_SIZE_MM, y * CELL_SIZE_MM),
                ((x + 1) * CELL_SIZE_MM, y * CELL_SIZE_MM),
                ((x + 1) * CELL_SIZE_MM, (y + 1) * CELL_SIZE_MM),
                (x * CELL_SIZE_MM, (y + 1) * CELL_SIZE_MM),
            ):
                world_x, world_y = self.world.structure_to_world(px, py)
                points.append(QPointF(world_x / CELL_SIZE_MM * cw, world_y / CELL_SIZE_MM * ch))
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(color)
            painter.drawPolygon(QPolygonF(points))
            if cell.deformation > 0:
                painter.setBrush(QColor("#303238"))
                painter.drawEllipse(
                    QPointF((x + 0.5) * cw, (y + 0.5) * ch),
                    max(1, cw * (0.12 + cell.deformation * 0.2)),
                    max(1, ch * (0.12 + cell.deformation * 0.2)),
                )
        painter.setPen(QPen(QColor("#343a40"), 0.5))
        for x in range(self.world.width + 1):
            painter.drawLine(round(x * cw), 0, round(x * cw), self.height())
        for y in range(self.world.height + 1):
            painter.drawLine(0, round(y * ch), self.width(), round(y * ch))
        for obj in self.world.objects:
            material = self.world.catalog[obj.material_id]
            color = QColor(heat_color(obj.temperature_C, material.color))
            width = max(4, obj.size_mm / CELL_SIZE_MM * cw)
            painter.setBrush(color)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.drawEllipse(QPointF(obj.x_mm / CELL_SIZE_MM * cw, obj.y_mm / CELL_SIZE_MM * ch), width / 2, width / 2)
        for particle in self.world.particles:
            alpha = max(20, min(220, round(220 * particle.lifetime_s / 3)))
            colors = {"smoke": "#858585", "dust": "#b7a993", "sparks": "#ff9c32", "debris": "#b4b1a8", "splash": "#62b9e8"}
            color = QColor(colors.get(particle.kind, "#aaaaaa"))
            color.setAlpha(alpha)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(color)
            point = QPointF(particle.x_mm / CELL_SIZE_MM * cw, particle.y_mm / CELL_SIZE_MM * ch)
            radius_x = max(1, particle.size_mm * cw / CELL_SIZE_MM)
            radius_y = max(1, particle.size_mm * ch / CELL_SIZE_MM)
            if particle.kind == "debris":
                painter.save()
                painter.translate(point)
                painter.rotate(particle.rotation_deg)
                painter.drawRect(QRectF(-radius_x / 2, -radius_y / 2, radius_x, radius_y))
                painter.restore()
            else:
                painter.drawEllipse(point, radius_x, radius_y)


class MaterialEditor(QDialog):
    """Editable material data page opened by double-clicking a swatch."""

    def __init__(self, material: Material, parent: QWidget | None = None) -> None:
        """Build an editor with units and short special-behavior explanations."""
        super().__init__(parent)
        self.material = material
        self.setWindowTitle(f"Material data — {material.name}")
        form = QFormLayout(self)
        self.fields: dict[str, QDoubleSpinBox] = {}
        self.name = QLineEdit(material.name)
        form.addRow("Name", self.name)
        self.category = QComboBox()
        self.category.addItems(CATEGORIES)
        self.category.setCurrentText(material.category)
        form.addRow("Category", self.category)
        self._add_number(form, "Density", "density_g_cm3", "g/cm³", material.density_g_cm3, minimum=0.001)
        self._add_number(form, f"{material.transition_label} temperature", "transition_temperature_C", "°C", material.transition_temperature_C)
        self.transition_label = QLineEdit(material.transition_label)
        form.addRow("Transition label", self.transition_label)
        self._add_number(form, "Specific heat", "specific_heat_J_kgK", "J/(kg·K)", material.specific_heat_J_kgK, minimum=0.001)
        self._add_number(form, "Thermal conductivity", "thermal_conductivity_W_mK", "W/(m·K)", material.thermal_conductivity_W_mK, minimum=0.001)
        self.failure = QComboBox()
        self.failure.addItems(("ductile", "brittle", "viscoelastic", "fluid"))
        self.failure.setCurrentText(material.failure_mode)
        form.addRow("Failure mode", self.failure)
        self.ignition = self._add_number(form, "Ignition temperature", "ignition_temperature_C", "°C (blank = none)", material.ignition_temperature_C or 0)
        self.has_ignition = QCheckBox("Has ignition temperature")
        self.has_ignition.setChecked(material.ignition_temperature_C is not None)
        form.addRow("", self.has_ignition)
        self.threshold = self._add_number(form, "Impact threshold", "impact_threshold_MPa", "MPa (blank = none)", material.impact_threshold_MPa or 0)
        self.has_threshold = QCheckBox("Has impact threshold")
        self.has_threshold.setChecked(material.impact_threshold_MPa is not None)
        form.addRow("", self.has_threshold)
        self.color = QComboBox()
        self.color.setEditable(True)
        self.color.addItem(material.color)
        form.addRow("Color", self.color)
        self.behaviors = QTextEdit()
        self.behaviors.setPlainText("\n".join(
            f"{item.get('name', 'Behavior')}: {item.get('description', '')}"
            for item in material.special_behaviors
        ))
        self.behaviors.setPlaceholderText("One behavior per line: Name: plain-language description")
        form.addRow("Special behaviors", self.behaviors)
        estimated = ", ".join(material.estimated_fields)
        if estimated:
            form.addRow("Reference note", QLabel(f"est. — {estimated}; impact values are illustrative game thresholds."))
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        form.addRow(buttons)

    def _add_number(self, form: QFormLayout, label: str, key: str, unit: str, value: float, minimum: float = 0.0) -> QDoubleSpinBox:
        field = QDoubleSpinBox()
        field.setRange(minimum, 1_000_000_000)
        field.setDecimals(3)
        field.setValue(value)
        field.setSuffix(f" {unit}")
        self.fields[key] = field
        form.addRow(label, field)
        return field

    def apply(self) -> None:
        """Apply validated field values to the material model."""
        updated = self.material.to_dict()
        for key, field in self.fields.items():
            updated[key] = field.value()
        updated["name"] = self.name.text().strip()
        updated["category"] = self.category.currentText()
        updated["transition_label"] = self.transition_label.text().strip()
        updated["ignition_temperature_C"] = self.ignition.value() if self.has_ignition.isChecked() else None
        updated["impact_threshold_MPa"] = self.threshold.value() if self.has_threshold.isChecked() else None
        updated["failure_mode"] = self.failure.currentText()
        updated["color"] = self.color.currentText()
        behaviors = []
        for line in self.behaviors.toPlainText().splitlines():
            if line.strip():
                name, separator, description = line.partition(":")
                if not separator or not name.strip() or not description.strip():
                    raise ValueError("Special behaviors must use 'Name: description' on each line")
                behaviors.append({"name": name.strip(), "description": description.strip()})
        updated["special_behaviors"] = behaviors
        candidate = Material.from_dict(updated)
        for key, value in candidate.to_dict().items():
            setattr(self.material, key, value)


class MainWindow(QMainWindow):
    """Main desktop window for painting, object setup, and simulation."""

    def __init__(self, catalog: MaterialCatalog) -> None:
        """Create the three principal workspace tabs."""
        super().__init__()
        self.catalog = catalog
        self.setWindowTitle("Material Sandbox")
        self.resize(1200, 800)
        self.world: MaterialWorld | None = None
        self._time_accumulator = 0.0
        self.timer = QTimer(self)
        self.timer.setInterval(round(FIXED_TIME_STEP_S * 1000))
        self.timer.timeout.connect(self._simulate_frame)
        self.tabs = QTabWidget()
        self.setCentralWidget(self.tabs)
        self.canvas = PainterCanvas()
        self.canvas.set_catalog(catalog)
        self._build_target_tab()
        self._build_object_tab()
        self._build_simulation_tab()
        self._build_palette()

    def _build_target_tab(self) -> None:
        page = QWidget()
        layout = QVBoxLayout(page)
        self.palette_container = QWidget()
        self.palette_layout = QVBoxLayout(self.palette_container)
        self.palette_scroll = QScrollArea()
        self.palette_scroll.setWidgetResizable(True)
        self.palette_scroll.setMaximumHeight(190)
        self.palette_scroll.setWidget(self.palette_container)
        layout.addWidget(self.palette_scroll)
        tools = QHBoxLayout()
        self.tool_buttons: list[QRadioButton] = []
        for tool in ("Brush", "Line", "Square"):
            button = QRadioButton(tool)
            button.setChecked(tool == "Brush")
            button.toggled.connect(lambda checked, t=tool.lower(): self.canvas.set_tool(t) if checked else None)
            self.tool_buttons.append(button)
            tools.addWidget(button)
        tools.addWidget(QLabel("Brush size"))
        self.brush_slider = QSlider(Qt.Orientation.Horizontal)
        self.brush_slider.setRange(1, 30)
        self.brush_slider.setValue(3)
        self.brush_slider.valueChanged.connect(self.canvas.set_brush_size)
        tools.addWidget(self.brush_slider)
        tools.addWidget(QLabel("Cell thickness"))
        self.cell_thickness = self._spin(10, 0.1, 1000, " mm")
        self.cell_thickness.valueChanged.connect(lambda value: setattr(self.canvas, "thickness_mm", value))
        tools.addWidget(self.cell_thickness)
        undo = QPushButton("Undo")
        undo.clicked.connect(self.canvas.undo)
        redo = QPushButton("Redo")
        redo.clicked.connect(self.canvas.redo)
        tools.addWidget(undo)
        tools.addWidget(redo)
        layout.addLayout(tools)
        layout.addWidget(self.canvas, 1)
        actions = QHBoxLayout()
        actions.addStretch()
        finish = QPushButton("Finished — open simulation")
        finish.clicked.connect(self.finish_structure)
        actions.addWidget(finish)
        layout.addLayout(actions)
        self.tabs.addTab(page, "Target")

    def _build_object_tab(self) -> None:
        page = QWidget()
        layout = QVBoxLayout(page)
        controls = QGroupBox("Thrown or dropped object")
        form = QFormLayout(controls)
        self.object_material = QComboBox()
        self._fill_material_combo(self.object_material)
        self.object_size = self._spin(20, 1, 500, " mm")
        self.object_thickness = self._spin(10, 0.1, 500, " mm")
        self.object_mass = QLabel()
        self.drop_height = self._spin(1, 0, 100000, " m")
        self.launch_speed = self._spin(0, 0, 1000, " m/s")
        self.launch_angle = self._spin(0, -180, 180, "°")
        self.start_x = self._spin(200, 0, self.canvas.columns * CELL_SIZE_MM, " mm")
        self.start_y = self._spin(0, 0, self.canvas.rows * CELL_SIZE_MM, " mm")
        for label, widget in (
            ("Material", self.object_material), ("Size", self.object_size),
            ("Thickness", self.object_thickness), ("Derived mass", self.object_mass),
            ("Drop height", self.drop_height), ("Launch speed (overrides drop)", self.launch_speed),
            ("Launch angle", self.launch_angle), ("Starting X", self.start_x), ("Starting Y", self.start_y),
        ):
            form.addRow(label, widget)
        for widget in (self.object_material, self.object_size, self.object_thickness):
            if isinstance(widget, QComboBox):
                widget.currentIndexChanged.connect(self._update_object_mass)
            else:
                widget.valueChanged.connect(self._update_object_mass)
        self._update_object_mass()
        layout.addWidget(controls)
        note = QLabel("Objects follow gravity and may heat on contact. Impacts use a documented energy-per-area game rule; there is no penetration, fuze, explosive, or fragment-generation model.")
        note.setWordWrap(True)
        layout.addWidget(note)
        layout.addStretch()
        self.tabs.addTab(page, "Object")

    def _build_simulation_tab(self) -> None:
        page = QWidget()
        layout = QVBoxLayout(page)
        self.sim_canvas = SimulationCanvas()
        layout.addWidget(self.sim_canvas, 1)
        controls = QHBoxLayout()
        play = QPushButton("Play")
        play.clicked.connect(self.timer.start)
        pause = QPushButton("Pause")
        pause.clicked.connect(self.timer.stop)
        reset = QPushButton("Reset")
        reset.clicked.connect(self.finish_structure)
        controls.addWidget(play)
        controls.addWidget(pause)
        controls.addWidget(reset)
        controls.addWidget(QLabel("Time scale"))
        self.time_scale = QSlider(Qt.Orientation.Horizontal)
        self.time_scale.setRange(5, 100)
        self.time_scale.setValue(100)
        controls.addWidget(self.time_scale, 1)
        self.time_scale_label = QLabel("1.00×")
        self.time_scale.valueChanged.connect(lambda value: self.time_scale_label.setText(f"{value / 100:.2f}×"))
        controls.addWidget(self.time_scale_label)
        self.sim_status = QLabel(f"Fixed step: {FIXED_TIME_STEP_S:.2f} s")
        controls.addWidget(self.sim_status)
        layout.addLayout(controls)
        structure = QHBoxLayout()
        structure.addWidget(QLabel("Structure X"))
        self.structure_x = self._spin(0, -10000, 10000, " mm")
        self.structure_y = self._spin(0, -10000, 10000, " mm")
        self.structure_angle = self._spin(0, -180, 180, "°")
        structure.addWidget(self.structure_x)
        structure.addWidget(QLabel("Y"))
        structure.addWidget(self.structure_y)
        structure.addWidget(QLabel("Orientation"))
        structure.addWidget(self.structure_angle)
        for field in (self.structure_x, self.structure_y, self.structure_angle):
            field.valueChanged.connect(self._update_structure_transform)
        layout.addLayout(structure)
        self.tabs.addTab(page, "Simulation")

    def _build_palette(self) -> None:
        for category, materials in self.catalog.by_category().items():
            group = QGroupBox(category)
            row = QHBoxLayout(group)
            for material in materials:
                swatch = QPushButton(material.name)
                swatch.setStyleSheet(
                    f"QPushButton {{ background: {material.color}; color: #101316; padding: 5px 8px; }}"
                    "QPushButton:checked { border: 2px solid #e8a84b; }"
                )
                swatch.setCheckable(True)
                swatch.setToolTip("Click to select; double-click to edit material data")
                swatch.clicked.connect(lambda checked=False, item=material: self._select_material(item))
                swatch.mouseDoubleClickEvent = lambda event, item=material: self._edit_material(item)
                row.addWidget(swatch)
            row.addStretch()
            self.palette_layout.addWidget(group)
        self.palette_layout.addStretch()

    def _fill_material_combo(self, combo: QComboBox) -> None:
        for material in self.catalog:
            combo.addItem(material.name, material.id)

    def _select_material(self, material: Material) -> None:
        self.canvas.material_id = material.id

    def _edit_material(self, material: Material) -> None:
        editor = MaterialEditor(material, self)
        if editor.exec() == QDialog.DialogCode.Accepted:
            try:
                editor.apply()
                self.catalog.save(MATERIALS_PATH)
                self.canvas.update()
                self.sim_canvas.update()
            except (ValueError, OSError) as exc:
                QMessageBox.warning(self, "Invalid material data", str(exc))

    def finish_structure(self) -> None:
        """Create a fresh world and object from the painter and object controls."""
        self.timer.stop()
        self._time_accumulator = 0.0
        self.world = MaterialWorld(self.canvas.columns, self.canvas.rows, self.catalog)
        self.world.cells = copy.deepcopy(self.canvas.cells)
        self.world.structure_x_mm = self.structure_x.value()
        self.world.structure_y_mm = self.structure_y.value()
        self.world.structure_angle_deg = self.structure_angle.value()
        material_id = self.object_material.currentData()
        speed = self.launch_speed.value()
        if speed == 0:
            speed = math.sqrt(2 * 9.81 * self.drop_height.value())
        angle = math.radians(self.launch_angle.value())
        self.world.objects.append(
            SimObject(
                material_id=material_id,
                x_mm=self.start_x.value(),
                y_mm=self.start_y.value(),
                size_mm=self.object_size.value(),
                thickness_mm=self.object_thickness.value(),
                velocity_x_m_s=speed * math.cos(angle),
                velocity_y_m_s=-speed * math.sin(angle),
            )
        )
        self.sim_canvas.world = self.world
        self.sim_canvas.update()
        self.tabs.setCurrentIndex(2)

    def _simulate_frame(self) -> None:
        if self.world is None:
            return
        scale = self.time_scale.value() / 100
        self._time_accumulator += FIXED_TIME_STEP_S * scale
        while self._time_accumulator >= FIXED_TIME_STEP_S:
            self.world.step(FIXED_TIME_STEP_S)
            self._time_accumulator -= FIXED_TIME_STEP_S
        self.sim_status.setText(f"t = {self.world.elapsed_s:.2f} s")
        self.sim_canvas.update()

    def _update_structure_transform(self) -> None:
        if self.world is None:
            return
        self.world.structure_x_mm = self.structure_x.value()
        self.world.structure_y_mm = self.structure_y.value()
        self.world.structure_angle_deg = self.structure_angle.value()
        self.sim_canvas.update()

    def _update_object_mass(self) -> None:
        if not hasattr(self, "object_material"):
            return
        material = self.catalog[self.object_material.currentData()]
        obj = SimObject(
            material.id, 0, 0,
            self.object_size.value(), self.object_thickness.value(),
        )
        self.object_mass.setText(f"{obj.mass_kg(material):.4f} kg")

    @staticmethod
    def _spin(value: float, minimum: float, maximum: float, suffix: str) -> QDoubleSpinBox:
        spin = QDoubleSpinBox()
        spin.setRange(minimum, maximum)
        spin.setDecimals(2)
        spin.setValue(value)
        spin.setSuffix(suffix)
        return spin


def _bresenham(start: tuple[int, int], end: tuple[int, int]) -> list[tuple[int, int]]:
    """Return integer grid coordinates along an inclusive line."""
    x0, y0 = start
    x1, y1 = end
    dx, sx = abs(x1 - x0), 1 if x0 < x1 else -1
    dy, sy = -abs(y1 - y0), 1 if y0 < y1 else -1
    error = dx + dy
    points = []
    while True:
        points.append((x0, y0))
        if x0 == x1 and y0 == y1:
            return points
        twice = 2 * error
        if twice >= dy:
            error += dy
            x0 += sx
        if twice <= dx:
            error += dx
            y0 += sy
