"""Current-user Chrome native host registration. Run from the final extracted folder."""
import sys
import re
import json
from pathlib import Path

def launcher_bytes(py, root):
    """Generate the Chrome-only shim without touching host registration."""
    if any(c in str(root)+str(py) for c in '%!&^|<>\n\r"') or not (str(py)+str(root)).isascii():
        sys.exit('Use a local ASCII-only folder and interpreter path without shell metacharacters.')
    if any(str(x).startswith('\\\\') for x in (py,root)): sys.exit('Use local folders only.')
    # cmd splits unquoted '=' when expanding positional parameters. In
    # particular %~2 can lose the handle in --parent-window=0. Keep the
    # original tail, including quotes. host.py validates the entire argv.
    launch = f'"{py}" -E -s -B "{root / "host.py"}" %*'
    return ('@echo off\r\n' + launch + '\r\n').encode('ascii')


def install():
    if sys.platform!='win32': sys.exit('Registration is Windows only.')
    import winreg
    root=Path(__file__).resolve().parent
    name='com.quantdesk.padlab'
    reg='Software\\Google\\Chrome\\NativeMessagingHosts\\'+name
    target=root/(name+'.json')
    cmd=root/'launch.cmd'
    args=sys.argv[1:]
    try: current=winreg.QueryValue(winreg.HKEY_CURRENT_USER,reg)
    except FileNotFoundError: current=None
    if args==['--remove']:
        if current!=str(target): sys.exit('Another installation or no registration. Nothing changed.')
        winreg.DeleteKey(winreg.HKEY_CURRENT_USER,reg)
        for f in (target,cmd): f.unlink(missing_ok=True)
        print('Removed host registration. Local test evidence retained.')
        return
    if current or cmd.exists() or target.exists(): sys.exit('Existing registration or generated files. Review before replacing.')
    if len(args)!=1 or not re.fullmatch('[a-p]{32}',args[0]): sys.exit('Supply the test extension ID from chrome://extensions.')
    py=Path(sys.executable).resolve()
    cmd.write_bytes(launcher_bytes(py, root))
    target.write_text(json.dumps(dict(name=name,description='Quant Desk local draft rehearsal',type='stdio',
        path=str(cmd),allowed_origins=['chrome-extension://'+args[0]+'/']),indent=2),encoding='utf8')
    winreg.SetValue(winreg.HKEY_CURRENT_USER,reg,winreg.REG_SZ,str(target))
    print('Registered for the current user. No service installed.')

if __name__=='__main__': install()
