# Paper Library

[中文](README.md) · [Detailed guide in Chinese](docs/guide.zh-CN.md) · [Release notes](RELEASE_NOTES.md) · [MIT license](LICENSE)

**Public beta · v0.2.0-beta.1**　[Testing and feedback](docs/BETA_TESTING.md) · [How the project creator, Codex and DeepSeek worked together](docs/development/README.md) (both in Chinese)

Turn a folder of PDFs into a searchable offline catalog. Browse notes, track reading progress and save links to papers and official repositories. Initial indexing keeps your PDFs in place. The interface and bundled Agent instructions are in Chinese.

**Try it without installing anything.** Extract the entire source ZIP and open `examples\demo\index.html`. Choose **先只读浏览** to browse in read-only mode. Search for `缓存`, open the title to preview a note or select **中文 PDF** to read the sample. The demo contains six original exercises and three notes.

![Offline catalog with filters, reading progress, PDFs and notes](docs/images/library.png)

## Set up with an Agent

Keep your personal PDFs outside the source folder. Replace the two example paths and send this request to an Agent with local file access.

> Follow `D:\Tools\Paper-Library\skills\paper-library\SKILL.md` to index `D:\Papers` in place. Show me the scope and proposed categories before writing. Ask before going online.

The [Agent guide](skills/paper-library/SKILL.md) covers category suggestions, reading progress and optional lookup of original papers and official repositories. You can specify progress by folder or by paper. Unspecified historical items start with unknown status.

## Install manually

On Windows, use Python 3.11 or newer. Open PowerShell in the extracted folder containing `pyproject.toml`. Replace `D:\Papers` with an existing folder. Dependency installation may need internet access.

```powershell
python -m pip install .
papers init "D:\Papers"
```

Open `index.html` in the papers folder. Keep `library.json` alongside it. Check any `incomplete` or `issues` entries for skipped content. If `papers` is missing from PATH, run `python papers.py` in the source folder in place of `papers`. Initialization leaves the default library unchanged.

## Edit and update

For editing, open the page in desktop Chrome or Edge. Select **启用标注** and grant access to the folder containing the page. The browser requests read and write access to the folder. The editor updates only `library.json` and `index.html`.

After adding PDFs, preview all eligible unregistered files.

```powershell
papers --root "D:\Papers" scan --recursive
papers --root "D:\Papers" plan-import
```

Review every proposed addition. Use the exact plan path printed in the preview.

```powershell
papers --root "D:\Papers" apply "<plan path>"
papers --root "D:\Papers" check
```

The [guide](docs/guide.zh-CN.md) covers `plan-status`, `plan-links`, migration and recovery. Use one writer at a time and let sync finish before switching devices. If only the webpage remains, restore the catalog before rebuilding. Personal pages may embed full notes. Keep them private and back up the entire library.
