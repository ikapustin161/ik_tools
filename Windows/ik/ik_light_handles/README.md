# IK Light Handles

[Русский](#русский) · 0.3.0 · Automated checks · Houdini 21.0.792 · Windows · Python 3.11.7 · PySide6 6.5.3

Position, aim and resize lights directly in the OBJ viewport.

<img src="preview.png" width="880" alt="IK Light Handles">

Grab the yellow frame to size an area light. Use the axis arrows to move it and the rings to rotate it. The yellow tip points the light at a target.

### How to open

**Scene View.** At the object level (`/obj`), select a supported area light such as a Grid light. Handles appear automatically in the viewport. There is no separate panel.

### Features

If an older RS_Area_OBJ_Handles package is installed, move its JSON outside the packages folder and restart Houdini. Both tools respond to the same selection.

Works with OBJ lights exposing `areasize1` and `areasize2`, including compatible Redshift lights. Rectangles and discs get resize handles. A Look At constraint disables manual rotation and aiming.

### Quick start

1. In the object-level Scene View select a Grid area light. The handles appear automatically.
2. Drag a corner to widen the softbox, then Shift-click a surface to aim. For snapped rotation, start dragging the ring **before** pressing Shift.

If a drag does nothing, check locks on the affected axes and their linked controls. Unlock them or drag one editable axis. A corner drag changes width and height together.

### Controls and shortcuts

Use the Windows column. Some shortcuts depend on pane focus and your key map. LMB, MMB and RMB mean left, middle and right mouse buttons.

| macOS | Windows | Action |
|---|---|---|
| `MMB + drag` | `MMB + drag` | Move in the view plane |
| `Shift+LMB` | `Shift+LMB` | Aim at a surface |
| `Drag → Shift` | `Drag → Shift` | Snap ring rotation |
| `RMB` | `RMB` | Adjust gizmo size, opacity and snap angle |

### Installation and compatibility

Install `ik_light_handles` using the [setup guide](../../README.md). [License](../../LICENSE).

---

## Русский

**IK Light Handles** · 0.3.0 · Автотесты · Houdini 21.0.792 · Windows · Python 3.11.7 · PySide6 6.5.3

Перемещение, наведение и изменение размера света во вьюпорте OBJ.

<img src="preview.png" width="880" alt="IK Light Handles">

Жёлтая рамка меняет размер источника, стрелки двигают его вдоль осей, кольца вращают. Жёлтый кончик отвечает за наведение.

### Как открыть

**Scene View.** На уровне объектов (`/obj`) выберите совместимый площадной источник света, например Grid. Манипуляторы появятся прямо во вьюпорте. Отдельной панели нет.

### Возможности

Если установлен старый пакет RS_Area_OBJ_Handles, перенесите его JSON за пределы папки packages и перезапустите Houdini. Оба инструмента реагируют на выбор одного и того же света.

Подходят источники OBJ с параметрами `areasize1` и `areasize2`, в том числе совместимые источники Redshift. Рамка размера есть у прямоугольников и дисков. При заданном Look At ручное вращение и наведение отключены.

### Как пользоваться

1. В Scene View на уровне объектов выберите площадной свет Grid. Манипулятор появится автоматически.
2. Потяните за угол рамки и укажите поверхность с зажатым Shift. Для вращения с шагом нажимайте Shift **после** начала перетаскивания кольца.

Если свет не реагирует на перетаскивание, проверьте блокировки осей и связанных контролов. Снимите блокировку или переместите свет по доступной оси. Угловой манипулятор меняет ширину и высоту вместе.

### Управление и горячие клавиши

Используйте столбец Windows. Часть сочетаний зависит от активной панели и раскладки. LMB, MMB и RMB означают левую, среднюю и правую кнопки мыши.

| macOS | Windows | Действие |
|---|---|---|
| `MMB + drag` | `MMB + drag` | Переместить в плоскости вида |
| `Shift+LMB` | `Shift+LMB` | Направить на поверхность |
| `Drag → Shift` | `Drag → Shift` | Вращать с угловым шагом |
| `RMB` | `RMB` | Настроить размер, прозрачность и шаг |

### Установка и совместимость

Подключите `ik_light_handles` по [инструкции](../../README.md#русский). [Лицензия](../../LICENSE).
