# IK Materials

[Русский](#русский) · 0.8.2 · Automated checks · Houdini 21.0.792 · Windows · Python 3.11.7 · PySide6 6.5.3

Browse and assign Redshift materials without leaving your current network.

<img src="preview.png" width="410" alt="IK Materials">

See Redshift Material Builders from `/mat` in a compact list. Organize finishes by group and color, then open a shader in a separate editor.

### How to open

**Pane tab.** Click **+** on the tab strip and choose **New Pane Tab Type → IK Materials**. You need a compatible Redshift installation to create and edit materials.

If the tab is missing from the list, open **Python Panel** from the same menu and select **IK Materials** in its toolbar.

### Features

Create OpenPBR or Incandescent builders, save a builder as a template, or apply one to a selection. The scene stores groups and order on its nodes. Requires Redshift for your Houdini build.

### Quick start

1. Open **IK Materials** as a pane tab. Right-click the list and choose **New Material → OpenPBR**. Rename the material with F2.
2. Select geometry, choose the material and use **Apply to Selection**. Double-click to edit the shader while keeping the main Network Editor in place.

Replace matches complete material names in VEX. Replacing `Coat` leaves `Coat-wet` alone. Unlock protected assignments before replacing. If a dynamic expression still uses the original material, review the skipped references before deleting it.

### Controls and shortcuts

Use the Windows column. Some shortcuts depend on pane focus and your key map. LMB, MMB and RMB mean left, middle and right mouse buttons.

| macOS | Windows | Action |
|---|---|---|
| `F2 / Return` | `F2 / Enter` | Rename |
| `Cmd+G / Cmd+D` | `Ctrl+G / Ctrl+D` | Group / duplicate |
| `Cmd+C / Cmd+V` | `Ctrl+C / Ctrl+V` | Copy / paste |
| `Shift+2× LMB` | `Shift+2× LMB` | Open in another window |
| `Option+drag` | `Alt+drag` | Drop on empty space to duplicate, on a material to replace it |
| `Cmd+Z / Cmd+Shift+Z` | `Ctrl+Z / Ctrl+Shift+Z` | Undo / redo |

### Installation and compatibility

Requires Redshift. Install `ik_materials` using the [setup guide](../../README.md). [License](../../LICENSE).

---

## Русский

**IK Materials** · 0.8.2 · Автотесты · Houdini 21.0.792 · Windows · Python 3.11.7 · PySide6 6.5.3

Список и назначение материалов Redshift без перехода в другую сеть.

<img src="preview.png" width="410" alt="IK Materials">

Панель показывает Redshift Material Builder из `/mat`. Разложите материалы по группам, отметьте цветом и откройте нужный шейдер в отдельном редакторе.

### Как открыть

**Вкладка.** Нажмите **+** в строке вкладок и выберите **New Pane Tab Type → IK Materials**. Для создания и редактирования материалов нужен совместимый Redshift.

Если вкладки нет в списке, откройте **Python Panel** в том же меню и выберите **IK Materials** в верхней части панели.

### Возможности

Создавайте материалы OpenPBR и Incandescent, сохраняйте их как шаблоны и назначайте на выделение. Группы и порядок хранятся на нодах сцены. Нужен Redshift для вашей сборки Houdini.

### Как пользоваться

1. Откройте вкладку **IK Materials**. Нажмите правой кнопкой в списке, выберите **New Material → OpenPBR** и переименуйте материал через F2.
2. Выделите геометрию, выберите материал и нажмите **Apply to Selection**. Двойной щелчок откроет шейдер, сохранив текущую сеть в основном редакторе.

При замене `Coat` ссылка на `Coat-wet` в VEX сохраняется. Перед заменой снимите блокировки с назначений. Если выражение по-прежнему использует исходный материал, проверьте пропущенные ссылки перед его удалением.

### Управление и горячие клавиши

Используйте столбец Windows. Часть сочетаний зависит от активной панели и раскладки. LMB, MMB и RMB означают левую, среднюю и правую кнопки мыши.

| macOS | Windows | Действие |
|---|---|---|
| `F2 / Return` | `F2 / Enter` | Переименовать |
| `Cmd+G / Cmd+D` | `Ctrl+G / Ctrl+D` | Сгруппировать / дублировать |
| `Cmd+C / Cmd+V` | `Ctrl+C / Ctrl+V` | Скопировать / вставить |
| `Shift+2× LMB` | `Shift+2× LMB` | Открыть в новом окне |
| `Option+drag` | `Alt+drag` | На пустом месте создать копию, на материале заменить его |
| `Cmd+Z / Cmd+Shift+Z` | `Ctrl+Z / Ctrl+Shift+Z` | Отменить / повторить |

### Установка и совместимость

Нужен Redshift. Подключите `ik_materials` по [инструкции](../../README.md#русский). [Лицензия](../../LICENSE).
