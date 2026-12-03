>>>>> lang=en
## 0.9.0 — release candidate (unpublished)

- Add insertion of final object keys, value removal, and object-key renaming to the native and standalone pure source-edit APIs, alongside value replacement; operations fail closed when no safe lossless splice is available.
- Apply 0.9 source diagnostics and the pinned 412-case conformance corpus, including 72 diagnostic fixtures with raw UTF-8 byte locations and EOF opener spans.
- Native uses the immutable 0.9 core pinned to the exact git revision c1d569f60b7f64fe94b5f022082a52c0bcac194e (C ABI 2); pure remains independent of native binaries. The package version is bumped to 0.9.0 for this release candidate; nothing is published yet.

### Documentation

- Expand README examples for dotted and literal-key paths, mixed arrays, String/Integer identity, multiline unfolding, byte-identical no-op and BOM/CRLF/EOF preservation. Clarify 0.9 byte diagnostics, safe refusal, ABI 2 and standalone pure usage; these additions are part of the 0.9.0 release candidate.

>>>>> lang=ru
## 0.9.0 — release-кандидат (не опубликован)

- Добавлена вставка конечных ключей объекта, удаление значений и переименование ключей объекта в native- и самостоятельный pure-API правки исходника наряду с заменой значений; операции безопасно отказывают, если нет надёжного lossless-сплайса.
- Применена диагностика исходника 0.9 и закреплён corpus из 412 фикстур, включая 72 диагностические фикстуры с позициями сырых байтов UTF-8 и EOF spans от opener.
- Native использует immutable ядро 0.9, закреплённое точным git-ревизией c1d569f60b7f64fe94b5f022082a52c0bcac194e (C ABI 2); pure не требует native-бинарников. Версия пакета повышена до 0.9.0 в этом release-кандидате; публикация ещё не выполнена.

### Документация

- Дополнены примеры README: dotted-пути и буквальные ключи, смешанные массивы, различие String/Integer, раскрытие многострочной замены, побайтовый no-op и сохранение BOM/CRLF/EOF. Уточнены байтовая диагностика 0.9, безопасные отказы, ABI 2 и самостоятельный pure-бэкенд; дополнения входят в release-кандидат 0.9.0.

>>>>> lang=zh
## 0.9.0 — 候选版本（未发布）

- 原生及独立纯实现的源文本编辑 API 在替换值之外，新增对象末尾键插入、值删除和对象键重命名；若无法安全无损拼接，操作会安全拒绝。
- 应用 0.9 源诊断及固定的 412 个一致性 fixture，包括 72 个诊断 fixture，检查原始 UTF-8 字节位置及从起始标记到 EOF 的区间。
- 原生后端使用固定到精确 git 修订 c1d569f60b7f64fe94b5f022082a52c0bcac194e 的不可变 0.9 核心（C ABI 2）；纯实现不需要原生二进制。此候选版本将包版本提升至 0.9.0；尚未发布。

### 文档

- 扩展 README 示例：点分路径与字面键、混合数组、String/Integer 区别、多行展开、逐字节 no-op 及 BOM/CRLF/EOF 保留。明确 0.9 字节诊断、安全拒绝、ABI 2 和独立纯实现用法；这些新增功能包含在 0.9.0 候选版本中。

