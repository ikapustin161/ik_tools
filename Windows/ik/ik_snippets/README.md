# IK Snippets

[Русский](#русский) · 1.5.0 · Automated checks · Houdini 21.0.792 · Windows · Python 3.11.7 · PySide6 6.5.3

Build a personal library of VEX snippets, node presets and notes.

<img src="preview.png" width="880" alt="IK Snippets">

Save a wrangle with its channel values or keep a connected group of nodes for another scene. In Houdini the panel is named **Snippets Library**.

### How to open

**Python Panel.** Click **+** on the tab strip and choose **New Pane Tab Type → Python Panel**. In the toolbar at the top of the new panel, choose **Snippets Library** from the interface menu.

### Features

Organize entries into categories. Reuse wrangles and presets from the Tab menu. The library starts empty. The demonstration entries in the screenshot are examples.

### Quick start

1. Open **Snippets Library → Wrangles**. Enter a name, choose Point, type `@P.y += 1;` and choose **Save New**.
2. Drag the entry into a SOP network to create a wrangle. Use **Preferences → Back Up Now** before moving the library. Keep its JSON and presets folder together.

**Revert** restores a stored value locally on the wrangle. An external control keeps its value. Use distinct preset names in backup archives, including differences beyond letter case. A conflicting archive is rejected before the library changes.

### Controls and shortcuts

Use the Windows column. Some shortcuts depend on pane focus and your key map. LMB, MMB and RMB mean left, middle and right mouse buttons.

| macOS | Windows | Action |
|---|---|---|
| `Tab → Snippets` | `Tab → Snippets` | Insert a compatible wrangle or preset |
| `2× LMB` | `2× LMB` | Insert an entry, or rename a category |
| `RMB → Snippets Library` | `RMB → Snippets Library` | Update or revert a linked wrangle |

### Installation and compatibility

Install `ik_snippets` using the [setup guide](../../README.md). [License](../../LICENSE).

---

## Русский

**IK Snippets** · 1.5.0 · Автотесты · Houdini 21.0.792 · Windows · Python 3.11.7 · PySide6 6.5.3

Личная библиотека фрагментов VEX, пресетов нод и заметок.

<img src="preview.png" width="880" alt="IK Snippets">

Сохраните врангл со значениями его параметров или перенесите в другую сцену целую группу связанных нод. В Houdini панель называется **Snippets Library**.

### Как открыть

**Python Panel.** Нажмите **+** в строке вкладок и выберите **New Pane Tab Type → Python Panel**. В верхней части новой панели откройте список интерфейсов и выберите **Snippets Library**.

### Возможности

Распределяйте записи по категориям. Добавляйте вранглы и пресеты из меню Tab. При первом запуске библиотека пустая. Записи на снимке созданы для примера.

### Как пользоваться

1. Откройте **Snippets Library → Wrangles**. Задайте имя, выберите Point, введите `@P.y += 1;` и нажмите **Save New**.
2. Перетащите запись в SOP-сеть, чтобы создать врангл. Перед переносом библиотеки нажмите **Preferences → Back Up Now**. Храните JSON и папку presets вместе.

**Revert** восстанавливает значение в самом врангле. Внешний контрол сохраняет своё значение. Давайте пресетам имена, которые различаются и без учёта регистра. При конфликте имён восстановление прерывается до изменения библиотеки.

### Управление и горячие клавиши

Используйте столбец Windows. Часть сочетаний зависит от активной панели и раскладки. LMB, MMB и RMB означают левую, среднюю и правую кнопки мыши.

| macOS | Windows | Действие |
|---|---|---|
| `Tab → Snippets` | `Tab → Snippets` | Вставить совместимый врангл или пресет |
| `2× LMB` | `2× LMB` | Вставить запись или переименовать категорию |
| `RMB → Snippets Library` | `RMB → Snippets Library` | Обновить запись из ноды или восстановить врангл из библиотеки |

### Установка и совместимость

Подключите `ik_snippets` по [инструкции](../../README.md#русский). [Лицензия](../../LICENSE).
