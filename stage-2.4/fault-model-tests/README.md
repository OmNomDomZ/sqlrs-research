# E3–E8. Моделирование отказов в тестах sqlrs

Ревизия `45e281ee987b5e591583b66cb64ec52b3d81dfc0`. В `source/` находятся только два исследовательских файла с сохранённой структурой путей.

- [Тесты prepare](source/backend/local-engine-go/internal/prepare/fault_model_research_test.go) охватывают E3, E4, E6, E7 и E8.
- [Тест очереди](source/backend/local-engine-go/internal/prepare/queue/fault_model_research_test.go) охватывает E5.

Тесты используют временную SQLite и файловые каталоги. Для прогона нужны исходники указанной ревизии и [fault-model.patch](fault-model.patch). Порядок подготовки новой копии и запуска описан в [общей инструкции](../../REPRODUCIBILITY.md#e3e8-и-e6c). [Историческое окружение](environment.txt) · [Исторические команды](commands.txt) · [Результаты и ограничения](summary-fault-model.md) · [Журналы](logs/)
