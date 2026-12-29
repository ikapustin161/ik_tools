# IK Tools for Houdini

Hi, I'm **Ilia Kapustin**, an Art Director & 3D Artist with 13+ years of experience in CGI and motion design for brands, campaigns and events.

I created this collection of plugins to make my everyday work in Houdini easier and bring some of the tools and workflows I’ve grown to love in Cinema 4D into Houdini.

All plugins come with editable source code. Feel free to explore, modify and adapt them to your own workflow. I only ask that you please don’t resell them in their original, unmodified form.

I hope you find them as useful as I do.

[Telegram](https://t.me/ikapustin_c4d) · [Instagram](https://www.instagram.com/ilia_kapustin/) · [Behance](https://www.behance.net/ikapustin)

Houdini 21.0.792 · macOS / Windows · Python 3.11.7 · PySide6 · [Русский](#русский)

Eight independent tools for animation, lighting, materials and scene preparation. Install just the ones you need. Every plugin includes editable source.

Install or remove tools · [macOS](Mac/README.md) · [Windows](Windows/README.md) · [License](LICENSE)

Choose **IK-Tools-Mac.zip** or **IK-Tools-Windows.zip** under Releases. Install one pack per machine. Windows tests include hython, mouse input in Houdini Indie 21.0.792, viewport light handles and drag and drop from File Explorer. The illustrations below show macOS.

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

## Changes since the first commit

- **1.0.0 · fe387fb** — Initial Mac pack with eight independent Houdini tools.
- **1.0.1 · 746af2b** — Added IK Controls examples and opening instructions for each tool.
- **1.0.2 · 59d4d6a** — Added the Windows pack and guides, Windows path handling in Localizer, safer Snippets writes and Timeline shortcuts across keyboard layouts.
- **1.0.5** — Includes the intervening Windows fixes and the following updates for both platforms. Versions 1.0.3 and 1.0.4 were internal builds.

### Fixes

- **Light Handles** checks locks on the affected axes and their referenced controls before a drag changes values.
- **Localizer** distinguishes a minus sign from a separator before a frame number, finds Unicode sequences inside folders with brackets and compares entire files before reuse. A private copy location protects neighbouring files. On Mac, cancellation is checked after an APFS clone and before replacement.
- **Materials** distinguishes full VEX paths such as `Coat` and `Coat-wet`. Locked assignments stop replacement before any edit.
- **Plane Image** detects folders occupying a texture path and sizes the plane to the texture actually used. Windows also handles Explorer drops into floating network editors.
- **Signal** checks locks before baking or restoring a channel group, follows renamed parents when the original path is reused and shares noise settings across components.
- **Snippets** restores wrangle values locally without writing through to linked controls. Backup restore rejects conflicting preset names, including case and Unicode normalization collisions.
- **Controls and Timeline** have updated guides and additional tests for animation, linked parameters, duplicated objects and fractional keyframes.

### Verification

Houdini 21.0.792 with Redshift. All 80 scenarios from ten independent rounds passed on both systems after fixes, along with 36 earlier checks per system and two additional Mac checks. The final runs used hython. Interactive mouse tests were performed on earlier builds. The separate Windows Signal benchmark took 77 µs per signal per frame against a target below 60 µs. Removal took 5.2 ms against a target below 6 ms.

## Русский

Привет! Меня зовут **Илья Капустин**, я арт-директор и 3D-артист с более чем 13-летним опытом работы в CGI и моушн-дизайне для брендов, рекламных кампаний и мероприятий.

Я создал эту коллекцию плагинов, чтобы облегчить себе повседневную работу в Houdini и привнести в неё некоторые инструменты и принципы работы, которые полюбились мне в Cinema 4D.

Все плагины поставляются с открытым для редактирования исходным кодом. Вы можете изучать их, дорабатывать и адаптировать под собственные задачи. Единственная просьба — пожалуйста, не продавайте их в исходном, неизменённом виде.

Надеюсь, они окажутся для вас такими же полезными, как и для меня.

[Telegram](https://t.me/ikapustin_c4d) · [Instagram](https://www.instagram.com/ilia_kapustin/) · [Behance](https://www.behance.net/ikapustin)

Houdini 21.0.792 · macOS / Windows · Python 3.11.7 · PySide6

Выберите нужные инструменты для анимации, света, материалов и работы с файлами. Каждый плагин можно поставить отдельно. В комплекте полный редактируемый код.

Установка и удаление · [macOS](Mac/README.md#русский) · [Windows](Windows/README.md#русский) · [Лицензия](LICENSE)

В разделе Releases выберите **IK-Tools-Mac.zip** или **IK-Tools-Windows.zip** для своей системы. На Windows проверены hython, работа мышью в Houdini Indie 21.0.792, манипуляторы света во вьюпорте и перенос файлов из Проводника. Иллюстрации ниже сделаны на macOS.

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

## Изменения с первого коммита

- **1.0.0 · fe387fb** — Первый набор из восьми инструментов для Mac.
- **1.0.1 · 746af2b** — Добавлены примеры IK Controls и инструкции по открытию каждого плагина.
- **1.0.2 · 59d4d6a** — Вышел Windows-пакет с инструкциями. Доработаны пути в Localizer, запись библиотеки Snippets и горячие клавиши Timeline при смене раскладки.
- **1.0.5** — Включены исправления внутренних Windows-сборок 1.0.3 и 1.0.4, обновлены обе платформы.

### Исправления

- **Light Handles** проверяет блокировки осей и связанных контролов до изменения размера или положения света.
- **Localizer** различает дефис и знак отрицательного кадра, находит последовательности со сложными символами в папках со скобками, сравнивает файлы целиком. Временная копия больше не затирает соседний файл. На Mac отмена проверяется и после быстрого клонирования APFS до замены файла.
- **Materials** сохраняет ссылку на `Coat-wet` при замене `Coat` в VEX. Заблокированное назначение останавливает замену до первой правки.
- **Plane Image** обнаруживает папку на месте текстуры и выставляет пропорции по фактически подключённой картинке. В Windows исправлен перенос из Проводника в плавающий Network Editor.
- **Signal** проверяет блокировки каналов перед запеканием и восстановлением. Сохраняет привязку при переименовании родителя и повторном использовании старого пути. Общие параметры шума считываются один раз для всех компонент.
- **Snippets** восстанавливает параметры врангла без изменения внешних контролов. При конфликте имён пресетов из-за регистра или разных представлений Unicode восстановление прерывается до замены библиотеки.
- **Controls и Timeline** получили обновлённые инструкции и проверки анимации, связей, копий объектов и дробных ключей.

### Проверка

Houdini 21.0.792 с Redshift. После исправлений на каждой платформе прошли 80 сценариев десяти независимых раундов и 36 прежних проверок. На Mac дополнительно прошли две проверки. Финальные прогоны выполнены через hython. Действия мышью проверялись на предыдущих сборках. Отдельный замер Signal на Windows показал 77 мкс на сигнал за кадр при цели менее 60 мкс. Удаление заняло 5,2 мс при цели менее 6 мс.
