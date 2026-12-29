# IK Localizer

[Русский](#русский) · 0.1.3 · Automated checks · Houdini 21.0.792 · Windows · Python 3.11.7 · PySide6 6.5.3

Find missing assets and repair references before moving a scene.

<img src="preview.png" width="880" alt="IK Localizer">

The Assets tab shows file paths, sequences and missing frames. Refs lists node references in parameters, expressions and code. The example flags a missing geometry file.

### How to open

**Pane tab.** Click **+** on the tab strip and choose **New Pane Tab Type → IK Localizer**. Open a saved scene and refresh the asset list.

If the tab is missing from the list, open **Python Panel** from the same menu and select **IK Localizer** in its toolbar.

### Features

Before reusing an existing file, Localizer compares its entire contents. Large caches on network drives can take longer to check.

Filter with **Problems**. **Locate All** previews copies and relinks. **Make Relative** previews changes to node references. Review skipped items and unchecked rows before applying changes.

### Quick start

1. Save a copy of the scene and open **IK Localizer**. Refresh the list, then double-click a red row to find the node. Restore or relink missing files first.
2. Choose the project root, review the **Locate All** plan and confirm only the files you want. Save and reopen the scene to check the paths. Undo cannot remove files already copied to disk.

Use a pattern such as `snow-$F4.exr` for a sequence that crosses zero. Check the first and last frame and any gaps. Reuse compares entire files, which can take longer on network storage. Cancelling protects the current file until it is replaced. Files already copied stay on disk.

### Controls and shortcuts

Use the Windows column. Some shortcuts depend on pane focus and your key map. LMB, MMB and RMB mean left, middle and right mouse buttons.

| macOS | Windows | Action |
|---|---|---|
| `F5 / Cmd+R` | `F5 / Ctrl+R` | Refresh the scan |
| `Cmd+F` | `Ctrl+F` | Focus the filter |
| `Cmd+C` | `Ctrl+C` | Copy selected paths |
| `Return` | `Enter` | Jump to the node |

### Installation and compatibility

Install `ik_localizer` using the [setup guide](../../README.md). [License](../../LICENSE).

---

## Русский

**IK Localizer** · 0.1.3 · Автотесты · Houdini 21.0.792 · Windows · Python 3.11.7 · PySide6 6.5.3

Ищет потерянные файлы и помогает подготовить сцену к переносу.

<img src="preview.png" width="880" alt="IK Localizer">

На вкладке Assets видны пути, последовательности и пропуски кадров. Refs показывает ссылки на ноды в параметрах, выражениях и коде. В примере не найден файл геометрии.

### Как открыть

**Вкладка.** Нажмите **+** в строке вкладок и выберите **New Pane Tab Type → IK Localizer**. Откройте сохранённую сцену и обновите список файлов.

Если вкладки нет в списке, откройте **Python Panel** в том же меню и выберите **IK Localizer** в верхней части панели.

### Возможности

Перед повторным использованием файла Localizer проверяет его содержимое целиком. Проверка больших кэшей на сетевых дисках может занять больше времени.

Фильтр **Problems** оставляет проблемные строки. **Locate All** показывает план копирования и замены путей, **Make Relative** — изменения ссылок на ноды. Перед применением просмотрите пропуски и снятые флажки.

### Как пользоваться

1. Сохраните копию сцены и откройте **IK Localizer**. Обновите список и дважды нажмите на красную строку для перехода к ноде. Сначала найдите или замените потерянные файлы.
2. Выберите корневую папку проекта, проверьте план **Locate All** и подтвердите нужные файлы. Сохраните и заново откройте сцену для проверки. Undo не удалит уже скопированные файлы с диска.

Для последовательности с кадрами до и после нуля подойдёт шаблон `snow-$F4.exr`. Проверьте границы диапазона и пропуски. Перед повторным использованием файлы сравниваются целиком. На сетевом диске это может занять больше времени. При отмене до замены текущего файла сохраняется его прежняя версия. Уже скопированные файлы остаются на диске.

### Управление и горячие клавиши

Используйте столбец Windows. Часть сочетаний зависит от активной панели и раскладки. LMB, MMB и RMB означают левую, среднюю и правую кнопки мыши.

| macOS | Windows | Действие |
|---|---|---|
| `F5 / Cmd+R` | `F5 / Ctrl+R` | Повторить проверку |
| `Cmd+F` | `Ctrl+F` | Перейти к фильтру |
| `Cmd+C` | `Ctrl+C` | Скопировать выбранные пути |
| `Return` | `Enter` | Перейти к ноде |

### Установка и совместимость

Подключите `ik_localizer` по [инструкции](../../README.md#русский). [Лицензия](../../LICENSE).
