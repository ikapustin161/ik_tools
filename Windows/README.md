# IK Tools · Windows

Automated checks · Houdini 21.0.792 · Windows · Python 3.11.7 · PySide6 6.5.3 · [Русский](#русский)

Each tool has its own source folder and a matching JSON package. Open a tool below for screenshots, controls and a short walkthrough. IK Materials requires a compatible Redshift installation. Windows tests include hython, mouse input in Houdini Indie 21.0.792, viewport light handles and drag and drop from File Explorer. The illustrations are from macOS.

| Tool | Module | Purpose |
|---|---|---|
| [IK Timeline](ik/ik_timeline/README.md) | `ik_timeline` | Edit native Houdini keyframes in a Dope Sheet and an F-Curve editor. |
| [IK Controls](ik/ik_controls/README.md) | `ik_controls` | Use one panel to resize an object, adjust the camera lens and change the color and intensity of a light. |
| [IK Light Handles](ik/ik_light_handles/README.md) | `ik_light_handles` | Position, aim and resize lights directly in the OBJ viewport. |
| [IK Localizer](ik/ik_localizer/README.md) | `ik_localizer` | Find missing assets and repair references before moving a scene. |
| [IK Materials](ik/ik_materials/README.md) | `ik_materials` | Browse and assign Redshift materials without leaving your current network. |
| [IK Plane Image](ik/ik_planeImage/README.md) | `ik_planeImage` | Drop an image into a network to build a textured plane. |
| [IK Signal](ik/ik_signal/README.md) | `ik_signal` | Animate a parameter with a base curve and stacked modifiers. |
| [IK Snippets](ik/ik_snippets/README.md) | `ik_snippets` | Build a personal library of VEX snippets, node presets and notes. |

**Updating to 1.0.5** · Back up your tools and Snippets library. Close Houdini, update the selected tool folders and their matching package files, then restart. Keep your user data and unrelated packages.

## Install one or more tools

1. In Houdini’s Python Shell run `hou.homeHoudiniDirectory()`. This is your preferences folder, called `<prefs>` below. Save your work and quit Houdini.
2. Extract **IK-Tools-Windows.zip** and open **Windows**. Back up any existing IK tools and customizations. Copy the file `packages/ik.json` to `<prefs>/packages/ik.json` once. Create missing directories. Merge folders carefully to keep unrelated packages.
3. For each chosen module, copy its whole folder from `ik/` into `<prefs>/ik/` and its matching JSON from `ik/packages/` into `<prefs>/ik/packages/`. Keep the letter case. To install everything, merge the contents of both folders into their counterparts in the profile.
4. Restart Houdini and follow the steps for your tool below.

### How to open each tool

| Tool | How to open |
|---|---|
| IK Controls | **Pane tab.** Click **+** on the tab strip and choose **New Pane Tab Type → IK Controls**. For a floating window, right-click a parameter label and choose **IK Controls → Open Panel**. |
| IK Timeline | **Pane tab.** Click **+** on the tab strip and choose **New Pane Tab Type → IK Timeline**. Select an animated object, move the pointer over the panel and press **Shift+H** to frame the keys. |
| IK Signal | **Pane tab.** Click **+** on the tab strip and choose **New Pane Tab Type → IK Signal**. To start from a parameter, right-click its label and choose **IK Signal → Add Signal**. You can also open the editor with **IK Signal → Open IK Signal**. |
| IK Localizer | **Pane tab.** Click **+** on the tab strip and choose **New Pane Tab Type → IK Localizer**. Open a saved scene and refresh the asset list. |
| IK Materials | **Pane tab.** Click **+** on the tab strip and choose **New Pane Tab Type → IK Materials**. You need a compatible Redshift installation to create and edit materials. |
| IK Light Handles | **Scene View.** At the object level (`/obj`), select a supported area light such as a Grid light. Handles appear automatically in the viewport. There is no separate panel. |
| IK Plane Image | **Network Editor.** Drag an image from File Explorer onto empty space in an OBJ or SOP network. The drop creates the plane. There is no separate panel. |
| IK Snippets | **Python Panel.** Click **+** on the tab strip and choose **New Pane Tab Type → Python Panel**. In the toolbar at the top of the new panel, choose **Snippets Library** from the interface menu. |

### Example · Timeline only

```text
<prefs>/
  packages/ik.json
  ik/
    packages/ik_timeline.json
    ik_timeline/
      python3.11libs/
      python_panels/
      …
```

If a tool is missing, check the two JSON locations and look for the module in `hou.houdiniPath()`. The Windows folder itself should not be inside the profile. Avoid duplicate installations.

## Update or remove

Close Houdini. Back up your work before replacing a module folder and its matching JSON. To disable one tool, move its JSON outside the package directories. To uninstall it, also remove its own folder. Keep the loader while any other IK tool uses it. For Snippets also move the generated `<prefs>/toolbar/ik_snippets_tab.shelf` out of the toolbar folder. Restart and check the remaining tools.

- **Snippets** uses `<prefs>/ik_data/snippets/snippets.json` by default. Preferences can point to an existing library. Back up the entire library directory, including presets. A previous version may keep the generated shelf inside the plugin. Avoid loading both copies.
- **Materials** stores templates in `<prefs>/ik_data/materials/templates/` unless `IK_MATERIALS_TEMPLATES` overrides it. Copy legacy templates from the old installation before updating. File logging is off unless `IK_MATERIALS_LOG=1`.
- Keep `ik_data`, personal settings and original assets when removing plugins. Menu tools and editing commands need their modules. Save a separate copy of a scene before removing any setup you still need to edit.

## Source and terms

Edit the Python, XML and panel files directly in a working copy. Test with a separate Houdini profile before deployment. Keep generated data out of the source tree. You can use these tools for paid projects and share copies free of charge with the [license](LICENSE). Selling unchanged plugins is prohibited. Modified versions may be sold under the license.

---

## Русский

Автотесты · Houdini 21.0.792 · Windows · Python 3.11.7 · PySide6 6.5.3

У каждого инструмента есть папка с исходниками и одноимённый JSON. Нажмите на название, чтобы увидеть скриншоты, управление и пример работы. Для IK Materials нужен совместимый Redshift. На Windows проверены hython, работа мышью в Houdini Indie 21.0.792, манипуляторы света во вьюпорте и перенос файлов из Проводника. Иллюстрации взяты из версии для macOS.

| Инструмент | Модуль | Для чего |
|---|---|---|
| [IK Timeline](ik/ik_timeline/README.md#русский) | `ik_timeline` | Редактор штатных ключей Houdini с режимами Dope Sheet и F-Curve. |
| [IK Controls](ik/ik_controls/README.md#русский) | `ik_controls` | В одной панели можно изменить размер объекта, настроить фокусное расстояние камеры, яркость и цвет света. |
| [IK Light Handles](ik/ik_light_handles/README.md#русский) | `ik_light_handles` | Перемещение, наведение и изменение размера света во вьюпорте OBJ. |
| [IK Localizer](ik/ik_localizer/README.md#русский) | `ik_localizer` | Ищет потерянные файлы и помогает подготовить сцену к переносу. |
| [IK Materials](ik/ik_materials/README.md#русский) | `ik_materials` | Список и назначение материалов Redshift без перехода в другую сеть. |
| [IK Plane Image](ik/ik_planeImage/README.md#русский) | `ik_planeImage` | Создаёт плоскость с текстурой при перетаскивании изображения в сеть. |
| [IK Signal](ik/ik_signal/README.md#русский) | `ik_signal` | Анимирует параметр с помощью базовой кривой и набора модификаторов. |
| [IK Snippets](ik/ik_snippets/README.md#русский) | `ik_snippets` | Личная библиотека фрагментов VEX, пресетов нод и заметок. |

**Обновление до 1.0.5** · Сохраните копии плагинов и библиотеки Snippets. Закройте Houdini, обновите папки нужных инструментов и соответствующие файлы пакетов, затем перезапустите Houdini. Сохраните пользовательские данные и остальные пакеты.

### Установка одного или нескольких плагинов

1. В Python Shell Houdini выполните `hou.homeHoudiniDirectory()`. Полученный путь обозначен ниже как `<prefs>`. Сохраните работу и закройте Houdini.
2. Распакуйте **IK-Tools-Windows.zip** и откройте **Windows**. Сохраните копию предыдущей установки и своих правок. Один раз скопируйте `packages/ik.json` в `<prefs>/packages/ik.json`. Создайте недостающие каталоги. Объединяйте содержимое папок, чтобы сохранить остальные пакеты.
3. Для каждого выбранного модуля перенесите его папку целиком из `ik/` в `<prefs>/ik/`, а одноимённый JSON из `ik/packages/` в `<prefs>/ik/packages/`. Сохраните регистр букв. Для полной установки объедините содержимое двух папок с соответствующими папками профиля.
4. Перезапустите Houdini и найдите свой инструмент в таблице ниже.

### Как открыть каждый инструмент

| Инструмент | Как открыть |
|---|---|
| IK Controls | **Вкладка.** Нажмите **+** в строке вкладок и выберите **New Pane Tab Type → IK Controls**. Для отдельного окна нажмите правой кнопкой на название параметра и выберите **IK Controls → Open Panel**. |
| IK Timeline | **Вкладка.** Нажмите **+** в строке вкладок и выберите **New Pane Tab Type → IK Timeline**. Выделите объект с анимацией, наведите курсор на панель и нажмите **Shift+H**, чтобы увидеть все ключи. |
| IK Signal | **Вкладка.** Нажмите **+** в строке вкладок и выберите **New Pane Tab Type → IK Signal**. Чтобы начать с параметра, нажмите правой кнопкой на его название и выберите **IK Signal → Add Signal**. Открыть редактор из этого же меню можно командой **Open IK Signal**. |
| IK Localizer | **Вкладка.** Нажмите **+** в строке вкладок и выберите **New Pane Tab Type → IK Localizer**. Откройте сохранённую сцену и обновите список файлов. |
| IK Materials | **Вкладка.** Нажмите **+** в строке вкладок и выберите **New Pane Tab Type → IK Materials**. Для создания и редактирования материалов нужен совместимый Redshift. |
| IK Light Handles | **Scene View.** На уровне объектов (`/obj`) выберите совместимый площадной источник света, например Grid. Манипуляторы появятся прямо во вьюпорте. Отдельной панели нет. |
| IK Plane Image | **Network Editor.** Перетащите изображение из Проводника на свободное место в сети OBJ или SOP. Плоскость создаётся при отпускании файла. Отдельной панели нет. |
| IK Snippets | **Python Panel.** Нажмите **+** в строке вкладок и выберите **New Pane Tab Type → Python Panel**. В верхней части новой панели откройте список интерфейсов и выберите **Snippets Library**. |

### Пример установки только Timeline

```text
<prefs>/
  packages/ik.json
  ik/
    packages/ik_timeline.json
    ik_timeline/
      python3.11libs/
      python_panels/
      …
```

Если инструмент не появился, проверьте расположение двух JSON и найдите модуль в `hou.houdiniPath()`. Саму папку Windows внутрь профиля копировать не нужно. Проверьте, нет ли дублирующихся установок.

### Обновление и удаление

Закройте Houdini. Перед заменой папки модуля и его JSON сохраните резервную копию. Чтобы отключить плагин, перенесите его JSON за пределы папок пакетов. Для удаления также уберите папку модуля. Оставьте загрузчик, пока им пользуется хотя бы один инструмент IK. Для Snippets дополнительно перенесите созданный файл `<prefs>/toolbar/ik_snippets_tab.shelf` за пределы toolbar. Перезапустите Houdini и проверьте остальные плагины.

- **Snippets** по умолчанию использует `<prefs>/ik_data/snippets/snippets.json`. В Preferences можно выбрать существующую библиотеку. Сохраняйте всю папку, включая пресеты. У старой версии файл меню Tab мог находиться внутри плагина. Не загружайте обе копии.
- **Materials** хранит шаблоны в `<prefs>/ik_data/materials/templates/`, если путь не переопределён через `IK_MATERIALS_TEMPLATES`. Перед обновлением скопируйте старые шаблоны в новое место. Запись журнала на диск включается через `IK_MATERIALS_LOG=1`.
- Сохраните папку `ik_data`, личные настройки и исходные ассеты. Для меню и команд редактирования нужны модули инструментов. Перед удалением нужного для работы сетапа сохраните отдельную копию сцены.

### Исходники и условия

Файлы Python, XML и описания панелей можно менять в рабочей копии. Проверяйте правки в отдельном профиле Houdini. Храните пользовательские данные отдельно от кода. Разрешены коммерческие проекты и бесплатная передача копий с [лицензией](LICENSE). Продажа неизменённых плагинов запрещена. Изменённые версии можно продавать на условиях лицензии.
