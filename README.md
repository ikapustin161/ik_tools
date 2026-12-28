# IK Tools for Houdini

Houdini 21.0.792 · macOS / Windows · Python 3.11.7 · PySide6 · [Русский](#русский)

Eight independent tools for animation, lighting, materials and scene preparation. Install just the ones you need. Every plugin includes editable source.

Install or remove tools · [macOS](Mac/README.md) · [Windows](Windows/README.md) · [License](LICENSE)

Choose **IK-Tools-Mac.zip** or **IK-Tools-Windows.zip** under Releases. Install one pack per machine. Windows checks use Houdini 21.0.792 with hython and offscreen Qt. Live viewport interaction still needs manual verification. The illustrations below show macOS.

### [IK Timeline](Mac/ik/ik_timeline/README.md)

Edit native Houdini keyframes in a Dope Sheet and an F-Curve editor.

**Pane tab.** Click **+** on the tab strip and choose **New Pane Tab Type → IK Timeline**. Select an animated object, move the pointer over the panel and press **Shift+H** to frame the keys.

<a href="Mac/ik/ik_timeline/README.md"><img src="Mac/ik/ik_timeline/preview.png" width="860" alt="IK Timeline"></a>

### [IK Signal](Mac/ik/ik_signal/README.md)

Animate a parameter with a base curve and stacked modifiers.

**Pane tab.** Click **+** on the tab strip and choose **New Pane Tab Type → IK Signal**. To start from a parameter, right-click its label and choose **IK Signal → Add Signal**. You can also open the editor with **IK Signal → Open IK Signal**.

<a href="Mac/ik/ik_signal/README.md"><img src="Mac/ik/ik_signal/preview.png" width="380" alt="IK Signal"></a>

### [IK Controls](Mac/ik/ik_controls/README.md)

Use one panel to resize an object, adjust the camera lens and change the color and intensity of a light.

**Pane tab.** Click **+** on the tab strip and choose **New Pane Tab Type → IK Controls**. For a floating window, right-click a parameter label and choose **IK Controls → Open Panel**.

<a href="Mac/ik/ik_controls/README.md"><img src="Mac/ik/ik_controls/preview.png" width="760" alt="IK Controls"></a>

### [IK Light Handles](Mac/ik/ik_light_handles/README.md)

Position, aim and resize lights directly in the OBJ viewport.

**Scene View.** At the object level (`/obj`), select a supported area light such as a Grid light. Handles appear automatically in the viewport. There is no separate panel.

<a href="Mac/ik/ik_light_handles/README.md"><img src="Mac/ik/ik_light_handles/preview.png" width="680" alt="IK Light Handles"></a>

### [IK Materials](Mac/ik/ik_materials/README.md)

Browse and assign Redshift materials without leaving your current network.

**Pane tab.** Click **+** on the tab strip and choose **New Pane Tab Type → IK Materials**. You need a compatible Redshift installation to create and edit materials.

<a href="Mac/ik/ik_materials/README.md"><img src="Mac/ik/ik_materials/preview.png" width="365" alt="IK Materials"></a>

### [IK Plane Image](Mac/ik/ik_planeImage/README.md)

Drop an image into a network to build a textured plane.

**Network Editor.** Drag an image from Finder or File Explorer onto empty space in an OBJ or SOP network. The drop creates the plane. There is no separate panel.

<a href="Mac/ik/ik_planeImage/README.md"><img src="Mac/ik/ik_planeImage/preview.png" width="330" alt="IK Plane Image"></a>

### [IK Localizer](Mac/ik/ik_localizer/README.md)

Find missing assets and repair references before moving a scene.

**Pane tab.** Click **+** on the tab strip and choose **New Pane Tab Type → IK Localizer**. Open a saved scene and refresh the asset list.

<a href="Mac/ik/ik_localizer/README.md"><img src="Mac/ik/ik_localizer/preview.png" width="860" alt="IK Localizer"></a>

### [IK Snippets](Mac/ik/ik_snippets/README.md)

Build a personal library of VEX snippets, node presets and notes.

**Python Panel.** Click **+** on the tab strip and choose **New Pane Tab Type → Python Panel**. In the toolbar at the top of the new panel, choose **Snippets Library** from the interface menu.

<a href="Mac/ik/ik_snippets/README.md"><img src="Mac/ik/ik_snippets/preview.png" width="860" alt="IK Snippets"></a>

[Back to top](#ik-tools-for-houdini)

---

## Русский

Houdini 21.0.792 · macOS / Windows · Python 3.11.7 · PySide6

Выберите нужные инструменты для анимации, света, материалов и работы с файлами. Каждый плагин можно поставить отдельно. В комплекте полный редактируемый код.

Установка и удаление · [macOS](Mac/README.md#русский) · [Windows](Windows/README.md#русский) · [Лицензия](LICENSE)

В разделе Releases выберите **IK-Tools-Mac.zip** или **IK-Tools-Windows.zip** для своей системы. На Windows тесты выполнены в Houdini 21.0.792 через hython и Qt вне экрана. Работу в интерактивном вьюпорте ещё предстоит проверить вручную. Иллюстрации ниже сделаны на macOS.

### [IK Timeline](Mac/ik/ik_timeline/README.md#русский)

Редактор штатных ключей Houdini с режимами Dope Sheet и F-Curve.

**Вкладка.** Нажмите **+** в строке вкладок и выберите **New Pane Tab Type → IK Timeline**. Выделите объект с анимацией, наведите курсор на панель и нажмите **Shift+H**, чтобы увидеть все ключи.

<a href="Mac/ik/ik_timeline/README.md#русский"><img src="Mac/ik/ik_timeline/preview.png" width="860" alt="IK Timeline"></a>

### [IK Signal](Mac/ik/ik_signal/README.md#русский)

Анимирует параметр с помощью базовой кривой и набора модификаторов.

**Вкладка.** Нажмите **+** в строке вкладок и выберите **New Pane Tab Type → IK Signal**. Чтобы начать с параметра, нажмите правой кнопкой на его название и выберите **IK Signal → Add Signal**. Открыть редактор из этого же меню можно командой **Open IK Signal**.

<a href="Mac/ik/ik_signal/README.md#русский"><img src="Mac/ik/ik_signal/preview.png" width="380" alt="IK Signal"></a>

### [IK Controls](Mac/ik/ik_controls/README.md#русский)

В одной панели можно изменить размер объекта, настроить фокусное расстояние камеры, яркость и цвет света.

**Вкладка.** Нажмите **+** в строке вкладок и выберите **New Pane Tab Type → IK Controls**. Для отдельного окна нажмите правой кнопкой на название параметра и выберите **IK Controls → Open Panel**.

<a href="Mac/ik/ik_controls/README.md#русский"><img src="Mac/ik/ik_controls/preview.png" width="760" alt="IK Controls"></a>

### [IK Light Handles](Mac/ik/ik_light_handles/README.md#русский)

Перемещение, наведение и изменение размера света во вьюпорте OBJ.

**Scene View.** На уровне объектов (`/obj`) выберите совместимый площадной источник света, например Grid. Манипуляторы появятся прямо во вьюпорте. Отдельной панели нет.

<a href="Mac/ik/ik_light_handles/README.md#русский"><img src="Mac/ik/ik_light_handles/preview.png" width="680" alt="IK Light Handles"></a>

### [IK Materials](Mac/ik/ik_materials/README.md#русский)

Список и назначение материалов Redshift без перехода в другую сеть.

**Вкладка.** Нажмите **+** в строке вкладок и выберите **New Pane Tab Type → IK Materials**. Для создания и редактирования материалов нужен совместимый Redshift.

<a href="Mac/ik/ik_materials/README.md#русский"><img src="Mac/ik/ik_materials/preview.png" width="365" alt="IK Materials"></a>

### [IK Plane Image](Mac/ik/ik_planeImage/README.md#русский)

Создаёт плоскость с текстурой при перетаскивании изображения в сеть.

**Network Editor.** Перетащите изображение из Finder или Проводника на свободное место в сети OBJ или SOP. Плоскость создаётся при отпускании файла. Отдельной панели нет.

<a href="Mac/ik/ik_planeImage/README.md#русский"><img src="Mac/ik/ik_planeImage/preview.png" width="330" alt="IK Plane Image"></a>

### [IK Localizer](Mac/ik/ik_localizer/README.md#русский)

Ищет потерянные файлы и помогает подготовить сцену к переносу.

**Вкладка.** Нажмите **+** в строке вкладок и выберите **New Pane Tab Type → IK Localizer**. Откройте сохранённую сцену и обновите список файлов.

<a href="Mac/ik/ik_localizer/README.md#русский"><img src="Mac/ik/ik_localizer/preview.png" width="860" alt="IK Localizer"></a>

### [IK Snippets](Mac/ik/ik_snippets/README.md#русский)

Личная библиотека фрагментов VEX, пресетов нод и заметок.

**Python Panel.** Нажмите **+** в строке вкладок и выберите **New Pane Tab Type → Python Panel**. В верхней части новой панели откройте список интерфейсов и выберите **Snippets Library**.

<a href="Mac/ik/ik_snippets/README.md#русский"><img src="Mac/ik/ik_snippets/preview.png" width="860" alt="IK Snippets"></a>

[К началу](#ik-tools-for-houdini)
