"""WSL 환경에서 Windows 터미널 창(PowerShell / Windows Terminal / pwsh / cmd)을
최대화하고 포그라운드로 가져온다.

WSL 외 환경(순수 리눅스 등)에서는 조용히 실패하고 영향을 주지 않는다.
"""

import shutil
import subprocess


_PS_SCRIPT = r"""
$ErrorActionPreference = 'SilentlyContinue'
Add-Type -Namespace W -Name N -MemberDefinition @"
[DllImport("user32.dll")] public static extern bool ShowWindowAsync(IntPtr hWnd, int nCmdShow);
[DllImport("user32.dll")] public static extern bool SetForegroundWindow(IntPtr hWnd);
[DllImport("user32.dll")] public static extern bool BringWindowToTop(IntPtr hWnd);
[DllImport("user32.dll")] public static extern IntPtr GetForegroundWindow();
[DllImport("user32.dll")] public static extern uint GetWindowThreadProcessId(IntPtr hWnd, out uint lpdwProcessId);
[DllImport("user32.dll")] public static extern bool AttachThreadInput(uint idAttach, uint idAttachTo, bool fAttach);
[DllImport("kernel32.dll")] public static extern uint GetCurrentThreadId();
"@

$names = @('powershell','pwsh','WindowsTerminal','wt','cmd','ConEmu64')
$procs = Get-Process | Where-Object {
    $_.MainWindowHandle -ne 0 -and $names -contains $_.ProcessName
}

foreach ($p in $procs) {
    $h = $p.MainWindowHandle
    # SW_RESTORE(9) 로 최소화 해제 후 SW_MAXIMIZE(3) 로 최대화
    [W.N]::ShowWindowAsync($h, 9) | Out-Null
    [W.N]::ShowWindowAsync($h, 3) | Out-Null

    # 포그라운드 점유 — AttachThreadInput 트릭으로 포커스 강제
    $fg = [W.N]::GetForegroundWindow()
    [uint32]$tFg = 0
    [W.N]::GetWindowThreadProcessId($fg, [ref]$tFg) | Out-Null
    $tCur = [W.N]::GetCurrentThreadId()
    [W.N]::AttachThreadInput($tCur, $tFg, $true) | Out-Null
    [W.N]::BringWindowToTop($h) | Out-Null
    [W.N]::SetForegroundWindow($h) | Out-Null
    [W.N]::AttachThreadInput($tCur, $tFg, $false) | Out-Null
}
"""


def maximize_terminal() -> bool:
    """현재 사용자의 PowerShell/터미널 창을 최대화하고 앞으로 가져온다.
    WSL 가 아닌 환경이거나 powershell.exe 호출이 실패하면 False 반환."""
    ps = shutil.which("powershell.exe")
    if not ps:
        return False
    try:
        subprocess.run(
            [ps, "-NoProfile", "-Command", _PS_SCRIPT],
            check=False,
            timeout=10,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        return True
    except Exception:
        return False
