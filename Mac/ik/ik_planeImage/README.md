# IK Plane Image

[Русский](#русский) · 0.1.1 · Tested in Houdini FX 21.0.792 · macOS · Python 3.11.7 · PySide6

Drop an image into a network to build a textured plane.

<img src="preview.png" width="420" alt="IK Plane Image">

Each image becomes an editable Grid → Reverse → UV Texture → UV Quick Shade chain. The plane faces +Z and keeps the original aspect ratio. Its longer edge measures two scene units.

### How to open

**Network Editor.** Drag an image from Finder onto empty space in an OBJ or SOP network. The drop creates the plane. There is no separate panel.

### Features

Drop several files to lay them out side by side. A saved scene uses `$HIP/tex`. An existing file with the same name is reused, even if its contents differ. Rename conflicting images first.

### Quick start

1. Save a scene, open a Network Editor and drag a PNG from Finder into an empty SOP network. Inspect the four nodes shown above.
2. For a separate geometry object, drop the file at OBJ level. An unsaved scene references the original file. Houdini runs the first external drop hook on its search path, so check hook order if another tool intercepts the drop.

An existing texture in `$HIP/tex` sets the aspect ratio of the plane. If a folder occupies the file name or the texture cannot be read, fix the conflict and drop the image again.

### Controls and shortcuts

On Mac use the macOS column. LMB, MMB and RMB mean left, middle and right mouse buttons.

| macOS | Windows | Action |
|---|---|---|
| `Finder → OBJ` | `Explorer → OBJ` | Create a geometry object per image |
| `Finder → SOP` | `Explorer → SOP` | Add the chain to the current network |
| `Cmd+Z` | `Ctrl+Z` | Undo the nodes from a drop. Copied files stay on disk |

### Installation and compatibility

Install `ik_planeImage` using the [setup guide](../../README.md). [License](../../LICENSE).

---

## Русский

**IK Plane Image** · 0.1.1 · Проверено в Houdini FX 21.0.792 · macOS · Python 3.11.7 · PySide6

Создаёт плоскость с текстурой при перетаскивании изображения в сеть.

<img src="preview.png" width="420" alt="IK Plane Image">

Для каждой картинки появляется редактируемая цепочка Grid → Reverse → UV Texture → UV Quick Shade. Плоскость обращена к +Z и сохраняет пропорции. Длинная сторона равна двум единицам сцены.

### Как открыть

**Network Editor.** Перетащите изображение из Finder на свободное место в сети OBJ или SOP. Плоскость создаётся при отпускании файла. Отдельной панели нет.

### Возможности

Несколько файлов выстраиваются в ряд. В сохранённой сцене текстуры берутся из `$HIP/tex`. Если имя совпадает, используется уже лежащий там файл, даже при другом содержимом. Заранее переименуйте такие картинки.

### Как пользоваться

1. Сохраните сцену, откройте Network Editor и перетащите PNG из Finder в пустую SOP-сеть. Проверьте четыре ноды, показанные выше.
2. Для отдельного объекта геометрии бросьте файл на уровне OBJ. В несохранённой сцене остаётся ссылка на оригинал. Houdini запускает первый обработчик внешнего перетаскивания в пути поиска. Если файл перехватывает другой инструмент, проверьте порядок обработчиков.

Пропорции плоскости задаёт фактическая текстура из `$HIP/tex`. Если место файла занимает папка или текстура не читается, устраните конфликт и снова перетащите изображение.

### Управление и горячие клавиши

На Mac используйте столбец macOS. LMB, MMB и RMB означают левую, среднюю и правую кнопки мыши.

| macOS | Windows | Действие |
|---|---|---|
| `Finder → OBJ` | `Explorer → OBJ` | Создать объект для каждой картинки |
| `Finder → SOP` | `Explorer → SOP` | Добавить цепочку в текущую сеть |
| `Cmd+Z` | `Ctrl+Z` | Отменить создание нод. Скопированные файлы останутся на диске |

### Установка и совместимость

Подключите `ik_planeImage` по [инструкции](../../README.md#русский). [Лицензия](../../LICENSE).
