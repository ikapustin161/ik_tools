# IK Controls

[Русский](#русский) · 3.10 · Houdini 21 · macOS

Bring parameters from different nodes into a single control panel.

<img src="preview.png" width="680" alt="IK Controls">

A camera rig and a hero object can share one panel. The source parameters link to controls on `/obj/Controls`, so changing a value updates the original object.

### Features

Promote one parameter, a selection or a whole tab. Arrange groups by node, rename controls and jump back to a source. The picture shows Arrange mode.

### Quick start

1. Right-click a parameter label and choose **IK Controls → Add to Controls**. Repeat on another object.
2. Choose **IK Controls → Open Panel**. Drag another parameter label onto the strip at the top. Use **Remove from Controls** to return values and animation to their sources before removing the tool.

### Controls and shortcuts

Windows bindings are for testing and remain unverified. LMB, MMB and RMB mean left, middle and right mouse buttons.

| macOS | Windows | Action |
|---|---|---|
| `Arrange + drag` | `Arrange + drag` | Reorder controls and groups |
| `RMB → Rename` | `RMB → Rename` | Rename a control or tab in Arrange |
| `Delete / Backspace` | `Delete / Backspace` | Remove selected controls in Arrange |

### Installation and compatibility

macOS · Houdini 21.0 · Python 3.11. Install `ik_controls` using the [setup guide](../../README.md). [License](../../LICENSE).

---

## Русский

**IK Controls** · 3.10 · Houdini 21 · macOS

Собирает параметры разных нод в одной панели.

<img src="preview.png" width="680" alt="IK Controls">

Камерой и главным объектом можно управлять из одного места. Исходные параметры ссылаются на контролы ноды `/obj/Controls`, поэтому изменения сразу видны на объектах.

### Возможности

Выносите один параметр, несколько параметров или целую вкладку. Группируйте их по нодам, переименовывайте и переходите к источнику. На снимке открыт режим Arrange.

### Как пользоваться

1. Нажмите правой кнопкой на подпись параметра и выберите **IK Controls → Add to Controls**. Повторите на другом объекте.
2. Выберите **IK Controls → Open Panel**. Перетащите ещё один параметр на верхнюю полоску. Перед удалением инструмента команда **Remove from Controls** вернёт исходникам значения и анимацию.

### Управление и горячие клавиши

Windows указан для предстоящей проверки. LMB, MMB и RMB означают левую, среднюю и правую кнопки мыши.

| macOS | Windows | Действие |
|---|---|---|
| `Arrange + drag` | `Arrange + drag` | Менять порядок контролов и групп |
| `RMB → Rename` | `RMB → Rename` | Переименовать контрол или вкладку в Arrange |
| `Delete / Backspace` | `Delete / Backspace` | Убрать выбранные контролы в Arrange |

### Установка и совместимость

macOS · Houdini 21.0 · Python 3.11. Подключите `ik_controls` по [инструкции](../../README.md#русский). [Лицензия](../../LICENSE).
