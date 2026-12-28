# PyInstaller: pyinstaller packaging/openroast.spec
import os
import sys

root = os.path.dirname(SPECPATH)
version = {}
with open(os.path.join(root, 'openroast', 'version.py')) as f:
    exec(f.read(), version)
version = version['__version__']

a = Analysis(
    [os.path.join(SPECPATH, 'launch.py')],
    pathex=[root],
    datas=[(os.path.join(root, 'openroast', 'static'), 'openroast/static')],
    hiddenimports=['matplotlib.backends.backend_qtagg'],
    excludes=['tkinter', 'PySide6', 'PyQt5', 'IPython', 'pytest'],
)
pyz = PYZ(a.pure)
exe = EXE(pyz, a.scripts, exclude_binaries=True, name='openroast',
          console=False)
folder = COLLECT(exe, a.binaries, a.datas, name='Openroast')

if sys.platform == 'darwin':
    app = BUNDLE(
        folder,
        name="Seth's Openroast.app",
        icon=os.path.join(root, 'openroast', 'static', 'icons',
                          'openroast-mac.icns'),
        bundle_identifier='io.github.buzzcauldron.openroast',
        version=version.split('-')[0],
        info_plist={
            # macOS ends programs that use Bluetooth without saying why.
            'NSBluetoothAlwaysUsageDescription':
                'Openroast controls the FreshRoast SR900 by Bluetooth.',
            'NSDocumentsFolderUsageDescription':
                'Openroast keeps your recipes and roasts in Documents.',
            'NSHighResolutionCapable': True,
        },
    )
