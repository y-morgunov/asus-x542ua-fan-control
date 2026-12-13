# X542UA.308 · EC observations / Наблюдения

ASUS X542UA, Arch Linux, 6.18.67-1-lts. Single machine, experimental interpretation. Исследован один ноутбук. Назначение регистров установлено по наблюдениям и может отличаться на других прошивках.

| Address / Адрес | Role / Назначение | Baseline / Исходные | Active / Рабочие |
|---|---|---|---|
| 0x537–0x53E | Temperature A / Пороги A | 40 45 50 55 60 65 80 90 | 65 67 68 69 70 71 80 90 |
| 0x597–0x59E | Temperature B / Пороги B | 42 47 52 57 62 67 75 90 | 69 70 71 72 73 74 75 90 |
| 0x540 | Suspected hysteresis / Вероятный гистерезис | 10 | 40 |
| 0x548 | Live low step / Малая скорость | 74 at idle / в простое | profile / профиль |
| 0x571 | EC temperature estimate / Оценка температуры EC | read only / чтение | °C |
| 0x93–0x94 | ec_sys tachometer / Тахометр | little endian | rpm ≈ 2156250 / count |

The tachometer uses the separate ec_sys interface. Zero counts are treated as a fault. Other addresses use the firmware RRAM and WRAM methods. Only the first six bytes of each temperature table are modified. The EC changes the speed byte autonomously.

Тахометр читается отдельно через ec_sys. Нулевой счётчик считается ошибкой. Остальные адреса доступны через методы прошивки RRAM и WRAM. В каждой температурной таблице меняются первые шесть байтов. Контроллер самостоятельно корректирует сигнал скорости.

## Prototype / Прототип

- Stock settings reached about 3500 rpm at 43 °C. Changing table A alone did not prevent the jump. Changing both tables removed it in the observed workload.
- При штатных порогах уже при 43 °C наблюдалось около 3500 об/мин. Изменения одной таблицы A оказалось недостаточно. После настройки обеих таблиц скачок в этом тесте исчез.
- The final prototype held 1040–1092 rpm for 45 consecutive samples at 46–51 °C. A stop test confirmed restoration by reading back both tables. This is not a long-term reliability test.
- В последних 45 замерах прототипа зафиксировано 1040–1092 об/мин при 46–51 °C. После остановки проверено восстановление обеих таблиц. Длительная надёжность не установлена.

Related projects / Сходные проекты — [ASUS Fan Control](https://github.com/dominiksalvet/asus-fan-control), [NBFC-Linux](https://github.com/nbfc-linux/nbfc-linux).
