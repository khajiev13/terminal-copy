# Run with Windows PowerShell 5.1 or PowerShell 7 on Windows.
param(
    [Parameter(Position=0)][string]$Command,
    [Parameter(Position=1)][string]$Address,
    [Parameter(Position=2)][string]$FilePath
)
$ErrorActionPreference = 'Stop'
$usage = "Usage: .\terminal-copy.ps1 pushtext ID FILE or .\terminal-copy.ps1 pulltext USER/ID"
if ($Command -in @('--help', '-h')) { Write-Output $usage; exit 0 }
if (($Command -notin @('pushtext','pulltext')) -or !$Address -or $args.Count -or
    ($Command -eq 'pushtext' -and !$FilePath) -or ($Command -eq 'pulltext' -and $FilePath)) {
    [Console]::Error.WriteLine($usage)
    exit 2
}

function Set-DesktopText([string]$Text) {
    # Windows Forms clipboard ownership and flushing require an STA thread.
    $space = [RunspaceFactory]::CreateRunspace()
    $worker = [PowerShell]::Create()
    try {
        $space.ApartmentState = 'STA'
        $space.ThreadOptions = 'ReuseThread'
        $space.Open()
        $worker.Runspace = $space
        [void]$worker.AddScript({
            param([string]$Value)
            $ErrorActionPreference = 'Stop'
            Add-Type -AssemblyName System.Windows.Forms
            $item = New-Object Windows.Forms.DataObject
            $item.SetData([Windows.Forms.DataFormats]::UnicodeText, $false, $Value)
            [Windows.Forms.Clipboard]::SetDataObject($item, $true, 10, 100)
        }).AddArgument($Text)
        [void]$worker.Invoke()
        if ($worker.HadErrors) { throw 'Could not write to the Windows clipboard.' }
    } finally {
        $worker.Dispose()
        $space.Dispose()
    }
}

# ProcessStartInfo on .NET Framework accepts one Windows argv string.
function ConvertTo-ProcessArgument([string]$Value) {
    $escaped = $Value -replace '(\\*)"', '$1$1\"' -replace '(\\+)$', '$1$1'
    return '"' + $escaped + '"'
}

$temporary = $null
$stream = $null
$process = $null
try {
    $sid = [Security.Principal.WindowsIdentity]::GetCurrent().User.Value
    $image = $env:TERMINAL_COPY_DOCKER_IMAGE
    if (!$image) { $image = 'terminal-copy-client:@@VERSION@@' }
    $options = @('run','--rm','--read-only','--cap-drop','ALL','--security-opt','no-new-privileges',
                 '-e','TERMINAL_COPY_SERVER')
    if ($env:TERMINAL_COPY_DOCKER_NETWORK) { $options += @('--network', $env:TERMINAL_COPY_DOCKER_NETWORK) }
    $docker = (Get-Command docker.exe -CommandType Application -TotalCount 1).Path
    if ($Command -eq 'pushtext') {
        $file = Get-Item -LiteralPath $FilePath
        if (!($file -is [IO.FileInfo])) { throw 'Select one regular file.' }
        $volume = $env:TERMINAL_COPY_DOCKER_VOLUME
        if (!$volume) { $volume = "terminal-copy-windows-$sid" }
        $options += @('-i','-v', ($file.FullName + ':/input/source:ro'), '--mount',
                      "type=volume,src=$volume,dst=/var/lib/terminal-copy", $image,
                      'pushtext','--',$Address,'/input/source')
        if ($MyInvocation.ExpectingInput) { $input | & $docker @options } else { & $docker @options }
        exit $LASTEXITCODE
    }

    $temporary = [IO.Path]::GetTempFileName()
    $acl = Get-Acl -LiteralPath $temporary
    $acl.SetSecurityDescriptorSddlForm("D:P(A;;FA;;;$sid)")
    Set-Acl -LiteralPath $temporary -AclObject $acl
    $stream = [IO.File]::Open($temporary, 'Open', 'ReadWrite', 'None')
    $options += @($image, 'python', '/opt/terminal-copy/desktop_bridge.py', '--', $Address)
    $start = New-Object Diagnostics.ProcessStartInfo
    $start.FileName = $docker
    $start.UseShellExecute = $false
    $start.RedirectStandardOutput = $true
    $start.Arguments = (($options | ForEach-Object { ConvertTo-ProcessArgument $_ }) -join ' ')
    $process = [Diagnostics.Process]::Start($start)
    $process.StandardOutput.BaseStream.CopyTo($stream)
    $process.WaitForExit()
    if ($process.ExitCode -ne 0) { exit $process.ExitCode }
    $stream.Position = 0
    $bytes = New-Object byte[] ([int]$stream.Length)
    [void]$stream.Read($bytes, 0, $bytes.Length)
    $text = ([Text.UTF8Encoding]::new($false, $true)).GetString($bytes)
    $text = $text -replace '\r\n|\r|\n', [Environment]::NewLine
    Set-DesktopText $text
    Write-Output "Copied $Address to the clipboard."
    exit 0
} catch {
    [Console]::Error.WriteLine($_.Exception.Message)
    exit 1
} finally {
    if ($process) { $process.Dispose() }
    if ($stream) { $stream.Dispose() }
    if ($temporary) { [IO.File]::Delete($temporary) }
}
