# IK Signal

[Русский](#русский) · 0.1.6 · Houdini 21 · macOS

Animate a parameter with a base curve and stacked modifiers.

<img src="preview.png" width="440" alt="IK Signal">

Add a pulse to scale or give a camera a subtle drift. The graph shows the combined result, individual components and the current frame.

### Features

Layer Noise, Sin, Bounce or other modifiers. Convert the result to keyframes for manual edits, or restore the procedural signal. Houdini evaluates the underlying CHOP network independently of the panel.

### Quick start

1. Right-click **Scale → IK Signal → Add Signal**. Use the label to target the whole tuple or a single field for one component.
2. Raise **Max** or add **Noise** and increase **Variation**. New signals start with equal Min and Max and zero variation. Drag across the graph to check the motion.

### Controls and shortcuts

Windows bindings are for testing and remain unverified. LMB, MMB and RMB mean left, middle and right mouse buttons.

| macOS | Windows | Action |
|---|---|---|
| `LMB + drag` | `LMB + drag` | Scrub on the graph |
| `RMB → Edit Signal` | `RMB → Edit Signal` | Open the signal from its target parameter |
| `Convert to Keyframes` | `Convert to Keyframes` | Bake the signal into keys |
| `Restore Signal` | `Restore Signal` | Return to procedural animation |

### Installation and compatibility

macOS · Houdini 21.0 · Python 3.11. Install `ik_signal` using the [setup guide](../../README.md). [License](../../LICENSE).

---

## Русский

**IK Signal** · 0.1.6 · Houdini 21 · macOS

Анимирует параметр с помощью базовой кривой и набора модификаторов.

<img src="preview.png" width="440" alt="IK Signal">

Добавьте пульсацию масштаба или лёгкое покачивание камеры. На графике видны итоговое движение, отдельные компоненты и текущий кадр.

### Возможности

Сочетайте Noise, Sin, Bounce и другие модификаторы. Преобразуйте результат в ключи для ручной правки или восстановите сигнал. Houdini вычисляет сеть CHOP независимо от панели.

### Как пользоваться

1. Нажмите правой кнопкой на **Scale → IK Signal → Add Signal**. Щелчок по подписи выберет все компоненты, по отдельному полю — одну.
2. Увеличьте **Max** или добавьте **Noise** и поднимите **Variation**. При создании Min и Max равны, а вариация нулевая. Проведите курсором по графику с зажатой кнопкой, чтобы увидеть движение.

### Управление и горячие клавиши

Windows указан для предстоящей проверки. LMB, MMB и RMB означают левую, среднюю и правую кнопки мыши.

| macOS | Windows | Действие |
|---|---|---|
| `LMB + drag` | `LMB + drag` | Прокрутить кадры на графике |
| `RMB → Edit Signal` | `RMB → Edit Signal` | Открыть сигнал с целевого параметра |
| `Convert to Keyframes` | `Convert to Keyframes` | Запечь движение в ключи |
| `Restore Signal` | `Restore Signal` | Вернуться к процедурной анимации |

### Установка и совместимость

macOS · Houdini 21.0 · Python 3.11. Подключите `ik_signal` по [инструкции](../../README.md#русский). [Лицензия](../../LICENSE).
