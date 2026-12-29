# IK Timeline

[Русский](#русский) · 0.3.12 · Automated checks · Houdini 21.0.792 · Windows · Python 3.11.7 · PySide6 6.5.3

Edit native Houdini keyframes in a Dope Sheet and an F-Curve editor.

<img src="preview.png" width="880" alt="IK Timeline">

Shift a camera move in time, then shape its acceleration without switching tools. The same keys appear in Houdini’s Animation Editor.

### How to open

**Pane tab.** Click **+** on the tab strip and choose **New Pane Tab Type → IK Timeline**. Select an animated object, move the pointer over the panel and press **Shift+H** to frame the keys.

If the tab is missing from the list, open **Python Panel** from the same menu and select **IK Timeline** in its toolbar.

### Features

Move several tracks together or stagger them by a fixed or random offset. Use Normalized View to compare channels with different value ranges. Copy Ease transfers the shape of the motion between keys.

![Dope Sheet](dope-sheet.png)

In Dope Sheet, the staggered tracks show when Orbit, Camera and Focus start moving.

### Quick start

1. Add **IK Timeline** as a pane tab. Select an animated object and frame its channels with **Shift+H**.
2. In **Dope Sheet**, drag the keys to adjust timing. Switch to **F-Curve** and drag a handle to change the acceleration. Keep the pointer over the panel while using shortcuts.

Use fractional frames to preserve timing when scaling keys. To stagger tracks, check the top-to-bottom order first. Repeating the operation measures offsets from the earliest start.

### Controls and shortcuts

Use the Windows column. Some shortcuts depend on pane focus and your key map. LMB, MMB and RMB mean left, middle and right mouse buttons.

| macOS | Windows | Action |
|---|---|---|
| `H` | `H` | Frame two or more selected keys, otherwise frame all |
| `Shift+H` | `Shift+H` | Frame all |
| `[ / ]` | `[ / ]` | Previous / next visible key |
| `Cmd+A / Esc` | `Ctrl+A / Esc` | Select all / clear selection or cancel drag |
| `Cmd+C / Cmd+V` | `Ctrl+C / Ctrl+V` | Copy keys / paste at the playhead |
| `Cmd+Shift+C / Cmd+Shift+V` | `Ctrl+Shift+C / Ctrl+Shift+V` | Copy / paste easing |
| `Cmd+Z / Cmd+Shift+Z` | `Ctrl+Z / Ctrl+Shift+Z` | Undo / redo |
| `Delete / Backspace` | `Delete / Backspace` | Delete keys |
| `Option+MMB` | `Alt+MMB` | Pan the view |

### Installation and compatibility

Install `ik_timeline` using the [setup guide](../../README.md). [License](../../LICENSE).

---

## Русский

**IK Timeline** · 0.3.12 · Автотесты · Houdini 21.0.792 · Windows · Python 3.11.7 · PySide6 6.5.3

Редактор штатных ключей Houdini с режимами Dope Sheet и F-Curve.

<img src="preview.png" width="880" alt="IK Timeline">

Сдвиньте движение камеры по времени, затем настройте ускорение по кривой. Те же ключи видны в Animation Editor Houdini.

### Как открыть

**Вкладка.** Нажмите **+** в строке вкладок и выберите **New Pane Tab Type → IK Timeline**. Выделите объект с анимацией, наведите курсор на панель и нажмите **Shift+H**, чтобы увидеть все ключи.

Если вкладки нет в списке, откройте **Python Panel** в том же меню и выберите **IK Timeline** в верхней части панели.

### Возможности

Сдвигайте несколько дорожек вместе или задайте им равномерную либо случайную задержку через Stagger. В Normalized View удобно сравнивать каналы разных масштабов. Copy Ease переносит характер движения между ключами.

![Dope Sheet](dope-sheet.png)

В Dope Sheet виден сдвиг начала движения на дорожках Orbit, Camera и Focus.

### Как пользоваться

1. Добавьте вкладку **IK Timeline**. Выберите анимированный объект и нажмите **Shift+H**, чтобы увидеть все каналы.
2. В **Dope Sheet** перетащите ключи по времени. Переключитесь в **F-Curve** и потяните за ручку касательной, чтобы изменить ускорение. Для горячих клавиш держите курсор над панелью.

При масштабировании ключей оставьте дробные кадры для точного тайминга. Перед сдвигом дорожек проверьте их порядок сверху вниз. При повторном сдвиге отсчёт начинается с самого раннего ключа.

### Управление и горячие клавиши

Используйте столбец Windows. Часть сочетаний зависит от активной панели и раскладки. LMB, MMB и RMB означают левую, среднюю и правую кнопки мыши.

| macOS | Windows | Действие |
|---|---|---|
| `H` | `H` | Показать выделенные ключи, если их хотя бы два, иначе все |
| `Shift+H` | `Shift+H` | Показать все ключи |
| `[ / ]` | `[ / ]` | Предыдущий / следующий видимый ключ |
| `Cmd+A / Esc` | `Ctrl+A / Esc` | Выделить всё / снять выделение или отменить перетаскивание |
| `Cmd+C / Cmd+V` | `Ctrl+C / Ctrl+V` | Скопировать ключи / вставить на текущем кадре |
| `Cmd+Shift+C / Cmd+Shift+V` | `Ctrl+Shift+C / Ctrl+Shift+V` | Скопировать / вставить сглаживание |
| `Cmd+Z / Cmd+Shift+Z` | `Ctrl+Z / Ctrl+Shift+Z` | Отменить / повторить |
| `Delete / Backspace` | `Delete / Backspace` | Удалить ключи |
| `Option+MMB` | `Alt+MMB` | Сдвинуть вид |

### Установка и совместимость

Подключите `ik_timeline` по [инструкции](../../README.md#русский). [Лицензия](../../LICENSE).
