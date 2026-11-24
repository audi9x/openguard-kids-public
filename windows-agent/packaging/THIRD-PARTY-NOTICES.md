# Build and bundled components

PyInstaller is used to freeze the Python application. Its bootloader exception permits distribution of the built application. See https://pyinstaller.org/en/stable/license.html.

Inno Setup 7.1.1 is the installer compiler, downloaded from the official immutable release and checked for a valid Authenticode signature (publisher Pyrsys B.V.). See https://jrsoftware.org/inno-setup.

Vietnamese.isl is the community Vietnamese translation by memecoder, based on the earlier translations by Vu Khac Hiep, Phung Tien Duong, and Le Duy Quang. It is distributed by the official Inno Setup repository and linked from https://jrsoftware.org/inno-setup/translations. Source: https://github.com/jrsoftware/issrc/blob/main/Files/Languages/Unofficial/Vietnamese.isl.

The generated native shield icon is repository source, not a downloaded brand asset. Frontend dependencies retain their own licenses. Runtime packages are listed in requirements.txt.

The Public Suffix List bundled with the Agent uses Mozilla Public License 2.0. The copy in `ogk_agent/public_suffix_list.dat` includes its upstream license notice, date and commit. Source: https://publicsuffix.org/list/public_suffix_list.dat.
