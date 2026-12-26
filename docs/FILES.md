# Files

The system service of a TwinCAT device reads and writes files, on ADS port 10000. Two servers here have it:

- **ads-rs** has one file, of 888 zeros, for the tests of its own client. A write changes nothing.
- **beckhoff-dotnet** keeps what is written. That is what this page is about.

## Whose code answers

The system service of beckhoff-dotnet is `SystemServiceServer` of Beckhoff's package SystemServer. It does the protocol, and it answers by itself:

| Request | Answer |
|---|---|
| Read, index group 700, offset 1 | The target description, in XML |
| Read, index group 803 | The routes of the router |
| ReadState, ReadDeviceInfo | Its own state (15, config), name and version |

It has no files and no state of index group 240. Those are in [Files.cs](../adapters/beckhoff-dotnet/src/Files.cs), written here, so the functionality matrix has `adapterCode` for them. A client that agrees with it agrees with our reading of the sources below, **not with TwinCAT**. The code shares nothing with any library that is tested against it.

| What | Source |
|---|---|
| Index groups 120 to 123, 131 to 133, 240 | Beckhoff's [AdsDef.h](https://github.com/Beckhoff/ADS/blob/86429369ae9ab01c51ab12c551fb72a7a7caa398/AdsLib/standalone/AdsDef.h) |
| The modes and the roots of a path | [FB_FileOpen](https://infosys.beckhoff.com/content/1033/tcplclib_tc2_system/30977547.html) |
| The bytes of open, read, write, close, delete and rename | [AdsFile.cpp](https://github.com/Beckhoff/ADS/blob/86429369ae9ab01c51ab12c551fb72a7a7caa398/AdsLib/AdsFile.cpp) |
| The entry of a list | The same file: a handle, and the structure WIN32_FIND_DATA of Windows |
| The 16 bytes of index group 240 | [SysServAccess.cpp](https://github.com/Beckhoff/ADS/blob/86429369ae9ab01c51ab12c551fb72a7a7caa398/AdsLib/SysServAccess.cpp) |

## What it has

A server starts with the directories `\data`, `\data\sub`, `\etc` and `\boot`, and the file `\etc\passwd` with 888 zeros. Everything is in memory: a new container starts over, and all clients of a server see the same files.

- The root of a path is 1 for the whole device or 4 for `\boot`, in the upper half of the index offset. A list has it there without a shift. 0 is the same as 1: AdsLib and ads-rs send it, and Beckhoff does not document it.
- `/` and `\` are the same, and upper and lower case too.
- Files are open to read, write or append, in binary, with or without `+`. Text mode gets 1795 (0x703).
- The flag that makes missing directories (0x40) is accepted and does nothing: AdsLib and ads-rs always send it. No request makes a directory or removes one.
- A name that is open for writing cannot be opened again, and an open file cannot be deleted, renamed or replaced: 1800 (0x708).
- A rename to a name that exists needs the flag 0x100. Without it, nothing changes and the answer is 1807 (0x70F).
- 64 files can be open at once, and 64 lists. All files together have 64 MiB at most.

| ADS error | When |
|---|---|
| 1793 (0x701) | Another request of the file services, such as seek or copy |
| 1795 (0x703) | A mode, a root or a handle it does not know |
| 1796 (0x704) | A read of a file that is open for writing only, or the other way around; a directory in place of a file |
| 1797 (0x705) | Too little room for a handle or an entry |
| 1798 (0x706) | A rename without two paths |
| 1800 (0x708) | The file is in use |
| 1802 (0x70A) | All files together would be too large |
| 1804 (0x70C) | No such file or directory, and the end of a list |
| 1807 (0x70F) | The new name of a rename exists |
| 1814 (0x716) | Too many files or lists are open |

Which of these a TwinCAT device gives in each case is not documented, except 1804. A client must not depend on them.

## State of the system service

`system-state` reads index group 240. The ADS state, the device state and the version are those of the fixture, and the restart index is 7.
