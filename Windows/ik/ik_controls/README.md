# IK Controls

[Русский](#русский) · 3.10 · Automated checks · Houdini 21.0.792 · Windows · Python 3.11.7 · PySide6 6.5.3

Use one panel to resize an object, adjust the camera lens and change the color and intensity of a light.

<img src="preview.png" width="760" alt="Ring, camera and light controls in one panel">

### How to open

- **Pane tab.** Click **+** next to the pane tabs and choose **New Pane Tab Type → IK Controls**.
- **Floating window.** Right-click a parameter label in **Parameters** or a node in the **Network Editor** and choose **IK Controls → Open Panel**.

If the tab is missing from the list, open **Python Panel** from the same menu and select **IK Controls** in its toolbar.

### Build the panel shown above

The panel starts empty in a new scene. This example uses a torus object named **Ring**, a camera and a light.

1. Select **Ring**. In **Parameters**, drag the **Uniform Scale** label onto **Drop parameters here** at the top of IK Controls. You can also right-click the label and choose **IK Controls → Add to Controls**.
2. Add **Rotate** from Ring, **Focal Length** and **Translate** from the camera, then **Intensity** and **Color** from the light. Rows are grouped by node by default. If grouping is off, choose **IK Controls → Group Controls by Node** in the parameter menu.
3. In IK Controls, drag the **Uniform Scale** slider or type a value and press **Enter**. The two views below use the same camera angle. Only the scale changes.
4. Type **50** in **Focal Length** to set a 50 mm lens. Click the **Color** swatch to choose a light color and drag **Intensity** to adjust brightness.

| Uniform Scale · 0.55 | Uniform Scale · 1 |
|---|---|
| ![Scale set to 0.55](scale-small.png) | ![Scale set to 1](scale-large.png) |
| ![Ring at 55 percent](small.png) | ![Ring at full size](large.png) |

Houdini stores the controls on `/obj/Controls`. In this example, the original scale on `/obj/Ring` reads `ch("/obj/Controls/Ring_scale")`. You can keep editing the ring from the panel while working on a different node.

### Arrange the controls

Click **Arrange** at the right of the drop strip (shown as **…** below). Drag groups or individual controls to reorder them. Right-click a control to rename it. Click the same button again to return to the sliders and fields.

<img src="arrange.png" width="510" alt="Arrange mode showing controls grouped under Ring, Camera and Key_Light">

You can also add several parameters or a whole tab. Use **Go to Source Node** to find the original. Before deleting the Controls node, use **IK Controls → Remove from Controls** on linked parameters to return their values and animation to the original nodes.

After moving a keyed parameter, scrub a few frames and check its dependent channels. Use **Make Separate Control** when a duplicated object needs its own control.

### Controls and shortcuts

Use the Windows column. Some shortcuts depend on pane focus and your key map. LMB, MMB and RMB mean left, middle and right mouse buttons.

| macOS | Windows | Action |
|---|---|---|
| `Arrange + drag` | `Arrange + drag` | Reorder controls and groups |
| `RMB → Rename` | `RMB → Rename` | Rename a control or tab in Arrange |
| `Delete / Backspace` | `Delete / Backspace` | Remove selected controls in Arrange |

### Installation and compatibility

Install `ik_controls` using the [setup guide](../../README.md). [License](../../LICENSE).

---

## Русский

**IK Controls** · 3.10 · Автотесты · Houdini 21.0.792 · Windows · Python 3.11.7 · PySide6 6.5.3

В одной панели можно изменить размер объекта, настроить фокусное расстояние камеры, яркость и цвет света.

<img src="preview.png" width="760" alt="Управление кольцом, камерой и светом в одной панели">

### Как открыть

- **Вкладка.** Нажмите **+** рядом с вкладками и выберите **New Pane Tab Type → IK Controls**.
- **Отдельное окно.** Нажмите правой кнопкой на название параметра в **Parameters** или на ноду в **Network Editor** и выберите **IK Controls → Open Panel**.

Если вкладки нет в списке, откройте **Python Panel** в том же меню и выберите **IK Controls** в верхней части панели.

### Как собрать панель со скриншота

В новой сцене панель изначально пустая. В примере используются тор с именем **Ring**, камера и источник света.

1. Выберите **Ring**. В **Parameters** захватите мышью название **Uniform Scale** и перетащите его на полоску **Drop parameters here** вверху IK Controls. Можно также нажать правой кнопкой на название и выбрать **IK Controls → Add to Controls**.
2. Добавьте **Rotate** с объекта Ring, **Focal Length** и **Translate** с камеры, затем **Intensity** и **Color** с источника света. По умолчанию параметры сгруппированы по нодам. Если группировка отключена, выберите **IK Controls → Group Controls by Node** в контекстном меню параметра.
3. В IK Controls потяните ползунок **Uniform Scale** или введите значение и нажмите **Enter**. На снимках ниже ракурс один и тот же. Меняется только масштаб кольца.
4. Введите **50** в поле **Focal Length**, чтобы установить фокусное расстояние 50 мм. Нажмите на образец **Color**, чтобы выбрать цвет света, и отрегулируйте яркость ползунком **Intensity**.

| Uniform Scale · 0,55 | Uniform Scale · 1 |
|---|---|
| ![Масштаб 0,55](scale-small.png) | ![Масштаб 1](scale-large.png) |
| ![Кольцо при масштабе 55 процентов](small.png) | ![Кольцо в полный размер](large.png) |

Houdini хранит контролы на ноде `/obj/Controls`. В этом примере параметр масштаба на `/obj/Ring` получает значение через `ch("/obj/Controls/Ring_scale")`. Даже если выбрать другую ноду, размер кольца по-прежнему можно менять из панели.

### Как настроить порядок

Нажмите **Arrange** справа от полоски для перетаскивания. На скриншоте кнопка выглядит как **…**. Перетащите группу или отдельный контрол на нужное место. Для переименования нажмите правой кнопкой на контрол. Повторное нажатие **Arrange** вернёт поля и ползунки.

<img src="arrange.png" width="510" alt="В режиме Arrange параметры сгруппированы по нодам Ring, Camera и Key_Light">

Можно добавлять сразу несколько параметров или целую вкладку. Команда **Go to Source Node** открывает исходную ноду. Перед удалением ноды Controls верните значения и анимацию исходным нодам через **IK Controls → Remove from Controls** на связанных параметрах.

После переноса параметра с ключами прокрутите несколько кадров и проверьте зависимые каналы. Если копии объекта нужен отдельный контрол, разделите связь через **Make Separate Control**.

### Управление и горячие клавиши

Используйте столбец Windows. Часть сочетаний зависит от активной панели и раскладки. LMB, MMB и RMB означают левую, среднюю и правую кнопки мыши.

| macOS | Windows | Действие |
|---|---|---|
| `Arrange + drag` | `Arrange + drag` | Менять порядок контролов и групп |
| `RMB → Rename` | `RMB → Rename` | Переименовать контрол или вкладку в Arrange |
| `Delete / Backspace` | `Delete / Backspace` | Убрать выбранные контролы в Arrange |

### Установка и совместимость

Подключите `ik_controls` по [инструкции](../../README.md#русский). [Лицензия](../../LICENSE).
