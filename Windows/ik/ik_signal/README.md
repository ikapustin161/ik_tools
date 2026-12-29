# IK Signal

[Русский](#русский) · 0.1.7 · Automated checks · Houdini 21.0.792 · Windows · Python 3.11.7 · PySide6 6.5.3

Animate a parameter with a base curve and stacked modifiers.

<img src="preview.png" width="440" alt="IK Signal">

Add a pulse to scale or give a camera a subtle drift. The graph shows the combined result, individual components and the current frame.

### How to open

**Pane tab.** Click **+** on the tab strip and choose **New Pane Tab Type → IK Signal**. To start from a parameter, right-click its label and choose **IK Signal → Add Signal**. You can also open the editor with **IK Signal → Open IK Signal**.

If the tab is missing from the list, open **Python Panel** from the same menu and select **IK Signal** in its toolbar.

### Features

Restoring a baked signal follows its original target across parent renames even if another node takes the old path.

Layer Noise, Sin, Bounce or other modifiers. Convert the result to keyframes for manual edits, or restore the procedural signal. Houdini evaluates the underlying CHOP network independently of the panel.

### Quick start

1. Right-click **Scale → IK Signal → Add Signal**. Use the label to target the whole tuple or a single field for one component.
2. Raise **Max** or add **Noise** and increase **Variation**. New signals start with equal Min and Max and zero variation. Drag across the graph to check the motion.

Unlock all affected axes before **Convert to Keyframes** or **Restore Signal**. If one axis is locked, the operation stops before changing the others. Save the scene after renaming a parent so the target path is current.

### Controls and shortcuts

Use the Windows column. Some shortcuts depend on pane focus and your key map. LMB, MMB and RMB mean left, middle and right mouse buttons.

| macOS | Windows | Action |
|---|---|---|
| `LMB + drag` | `LMB + drag` | Scrub on the graph |
| `RMB → Edit Signal` | `RMB → Edit Signal` | Open the signal from its target parameter |
| `Convert to Keyframes` | `Convert to Keyframes` | Bake the signal into keys |
| `Restore Signal` | `Restore Signal` | Return to procedural animation |

### Installation and compatibility

Install `ik_signal` using the [setup guide](../../README.md). [License](../../LICENSE).

---

## Русский

**IK Signal** · 0.1.7 · Автотесты · Houdini 21.0.792 · Windows · Python 3.11.7 · PySide6 6.5.3

Анимирует параметр с помощью базовой кривой и набора модификаторов.

<img src="preview.png" width="440" alt="IK Signal">

Добавьте пульсацию масштаба или лёгкое покачивание камеры. На графике видны итоговое движение, отдельные компоненты и текущий кадр.

### Как открыть

**Вкладка.** Нажмите **+** в строке вкладок и выберите **New Pane Tab Type → IK Signal**. Чтобы начать с параметра, нажмите правой кнопкой на его название и выберите **IK Signal → Add Signal**. Открыть редактор из этого же меню можно командой **Open IK Signal**.

Если вкладки нет в списке, откройте **Python Panel** в том же меню и выберите **IK Signal** в верхней части панели.

### Возможности

После переименования родителя восстановление запечённого сигнала находит исходный объект, даже если его старый путь заняла другая нода.

Сочетайте Noise, Sin, Bounce и другие модификаторы. Преобразуйте результат в ключи для ручной правки или восстановите сигнал. Houdini вычисляет сеть CHOP независимо от панели.

### Как пользоваться

1. Нажмите правой кнопкой на **Scale → IK Signal → Add Signal**. Щелчок по подписи выберет все компоненты, по отдельному полю — одну.
2. Увеличьте **Max** или добавьте **Noise** и поднимите **Variation**. При создании Min и Max равны, а вариация нулевая. Проведите курсором по графику с зажатой кнопкой, чтобы увидеть движение.

Перед **Convert to Keyframes** и **Restore Signal** разблокируйте все затронутые оси. Если одна ось заблокирована, остальные сохранят свои связи или ключи. После переименования родительской ноды сохраните сцену для обновления пути к цели.

### Управление и горячие клавиши

Используйте столбец Windows. Часть сочетаний зависит от активной панели и раскладки. LMB, MMB и RMB означают левую, среднюю и правую кнопки мыши.

| macOS | Windows | Действие |
|---|---|---|
| `LMB + drag` | `LMB + drag` | Прокрутить кадры на графике |
| `RMB → Edit Signal` | `RMB → Edit Signal` | Открыть сигнал с целевого параметра |
| `Convert to Keyframes` | `Convert to Keyframes` | Запечь движение в ключи |
| `Restore Signal` | `Restore Signal` | Вернуться к процедурной анимации |

### Установка и совместимость

Подключите `ik_signal` по [инструкции](../../README.md#русский). [Лицензия](../../LICENSE).
