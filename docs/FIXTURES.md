# Fixtures

A fixture describes the ADS device a server plays: `fixtures/<name>/fixture.json` ([schema](../fixtures/schema/ads-fixture.schema.json)). `print-fixture` prints the one in the image, so a consumer needs no copy.

`baseline` is the only one. Its AMS NetID is 192.0.2.10.1.1, from the documentation range, and its ADS port 25000. It has the symbols of these types:

- BOOL, BYTE, SINT, INT, UINT, DINT, UDINT, LINT, REAL, LREAL
- STRING(80), WSTRING(20)
- an array, a structure, an enumeration and an alias
- `Main.scratchDint` and `Main.scratchString`, to write to, and `Main.watched`, for notifications

## Rules

- `value` is the initial value. Values are little-endian and strings end with a null; STRING is Latin-1 and WSTRING UTF-16.
- The members of a structure have natural alignment, the default of TwinCAT 3. The server cannot declare padding at the end of a structure, so a fixture must not need it.
- Symbols are in index group 0x4020 (16416), in the order of the file and without gaps from offset 0.
- Numbers in `value` stay within what a double holds exactly, so that every JSON parser reads them.

`scripts/fixture.py data <symbol>` prints the expected bytes of a symbol.
