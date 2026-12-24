# IK Snippets

[Русский](#русский) · 1.5.0 · Houdini 21 · macOS

Build a personal library of VEX snippets, node presets and notes.

<img src="preview.png" width="880" alt="IK Snippets">

Save a wrangle with its channel values or keep a connected group of nodes for another scene. In Houdini the panel is named **Snippets Library**.

### Features

Organize entries into categories. Reuse wrangles and presets from the Tab menu. The library starts empty. The demonstration entries in the screenshot are examples.

### Quick start

1. Open **Snippets Library → Wrangles**. Enter a name, choose Point, type `@P.y += 1;` and choose **Save New**.
2. Drag the entry into a SOP network to create a wrangle. Use **Preferences → Back Up Now** before moving the library. Keep its JSON and presets folder together.

### Controls and shortcuts

Windows bindings are for testing and remain unverified. LMB, MMB and RMB mean left, middle and right mouse buttons.

| macOS | Windows | Action |
|---|---|---|
| `Tab → Snippets` | `Tab → Snippets` | Insert a compatible wrangle or preset |
| `2× LMB` | `2× LMB` | Insert an entry, or rename a category |
| `RMB → Snippets Library` | `RMB → Snippets Library` | Update or revert a linked wrangle |

### Installation and compatibility

macOS · Houdini 21.0 · Python 3.11. Install `ik_snippets` using the [setup guide](../../README.md). [License](../../LICENSE).

---

## Русский

**IK Snippets** · 1.5.0 · Houdini 21 · macOS

Личная библиотека фрагментов VEX, пресетов нод и заметок.

<img src="preview.png" width="880" alt="IK Snippets">

Сохраните врангл со значениями его параметров или перенесите в другую сцену целую группу связанных нод. В Houdini панель называется **Snippets Library**.

### Возможности

Распределяйте записи по категориям. Добавляйте вранглы и пресеты из меню Tab. При первом запуске библиотека пустая. Записи на снимке созданы для примера.

### Как пользоваться

1. Откройте **Snippets Library → Wrangles**. Задайте имя, выберите Point, введите `@P.y += 1;` и нажмите **Save New**.
2. Перетащите запись в SOP-сеть, чтобы создать врангл. Перед переносом библиотеки нажмите **Preferences → Back Up Now**. Храните JSON и папку presets вместе.

### Управление и горячие клавиши

Windows указан для предстоящей проверки. LMB, MMB и RMB означают левую, среднюю и правую кнопки мыши.

| macOS | Windows | Действие |
|---|---|---|
| `Tab → Snippets` | `Tab → Snippets` | Вставить совместимый врангл или пресет |
| `2× LMB` | `2× LMB` | Вставить запись или переименовать категорию |
| `RMB → Snippets Library` | `RMB → Snippets Library` | Обновить запись из ноды или восстановить врангл из библиотеки |

### Установка и совместимость

macOS · Houdini 21.0 · Python 3.11. Подключите `ik_snippets` по [инструкции](../../README.md#русский). [Лицензия](../../LICENSE).
