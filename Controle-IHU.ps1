<#!
.SYNOPSIS
  Read-only identification of authorized local copies of Volvo IHU PE files.
.DESCRIPTION
  Reads DiPO.exe and DipoClient.dll (optionally GraphicsLib.dll) from the supplied directory.
  Does not load or execute the files, alter firmware, or connect to a vehicle.
  Outputs JSON to stdout. Raw-file hashes do not replace runtime validation.
#>
[CmdletBinding()]
param([Parameter(Mandatory=$true)][string]$Folder)
$ErrorActionPreference = 'Stop'

function Inspect-PE([string]$Path) {
    $bytes = [IO.File]::ReadAllBytes($Path)
    function U16([int]$p) { if($p -lt 0 -or $p + 2 -gt $bytes.Length){throw 'PE read out of range'}; [BitConverter]::ToUInt16($bytes,$p) }
    function U32([int]$p) { if($p -lt 0 -or $p + 4 -gt $bytes.Length){throw 'PE read out of range'}; [BitConverter]::ToUInt32($bytes,$p) }
    function CString([int]$p) {
        if($p -lt 0 -or $p -ge $bytes.Length){throw 'String out of range'}
        $end=$p; while($end -lt $bytes.Length -and $end - $p -lt 1024 -and $bytes[$end] -ne 0){$end++}
        if($end -ge $bytes.Length -or $bytes[$end] -ne 0){throw 'Unterminated PE string'}
        [Text.Encoding]::ASCII.GetString($bytes,$p,$end-$p)
    }
    if((U16 0) -ne 0x5A4D){throw 'Not an MZ executable'}
    $pe=[int](U32 0x3c); if((U32 $pe) -ne 0x4550){throw 'Invalid PE signature'}
    $machine=U16 ($pe+4); $count=U16 ($pe+6); $optSize=U16 ($pe+20); $opt=$pe+24
    if($count -gt 96 -or $optSize -lt 96){throw 'Invalid section or optional header size'}
    $magic=U16 $opt; if($magic -ne 0x10b){throw 'Not a supported 32-bit PE file'}
    $imageBase=U32 ($opt+28); $headerSize=U32 ($opt+60); $dirCount=U32 ($opt+92)
    $sectionStart=$opt+$optSize
    $sections=@(for($i=0;$i -lt $count;$i++){
        $p=$sectionStart+40*$i
        if($p+40 -gt $bytes.Length){throw 'Truncated PE section table'}
        [pscustomobject]@{
            name=[Text.Encoding]::ASCII.GetString($bytes,$p,8).TrimEnd([char]0)
            virtualSize=U32 ($p+8); rva=U32 ($p+12); rawSize=U32 ($p+16); rawOffset=U32 ($p+20)
        }
    })
    function Offset([uint32]$rva,[uint32]$length=1){
        if([uint64]$rva+$length -le $headerSize -and [uint64]$rva+$length -le $bytes.Length){return [int]$rva}
        foreach($s in $sections){
            if($rva -lt $s.rva){continue}
            $delta=[uint64]$rva-$s.rva
            if($delta+$length -le $s.rawSize -and [uint64]$s.rawOffset+$delta+$length -le $bytes.Length){return [int]([uint64]$s.rawOffset+$delta)}
        }
        throw ('RVA {0:X8} has no available file bytes' -f $rva)
    }
    $exports=@(); $exportError=$null
    if($dirCount -gt 0 -and $optSize -ge 104){
        try {
            $rva=U32 ($opt+96); $size=U32 ($opt+100)
            if($rva -and $size -ge 40){
                $e=Offset $rva 40; $functions=U32 ($e+20); $names=U32 ($e+24)
                if($names -gt 100000 -or $functions -gt 100000){throw 'Unreasonable PE export count'}
                if($names -and $functions){
                    $funcTable=Offset (U32 ($e+28)) ($functions*4)
                    $nameTable=Offset (U32 ($e+32)) ($names*4)
                    $ordTable=Offset (U32 ($e+36)) ($names*2)
                    $exports=@(for($i=0;$i -lt $names;$i++) {
                        $name=CString (Offset (U32 ($nameTable+$i*4)))
                        $ord=U16 ($ordTable+$i*2)
                        if($ord -ge $functions){throw 'Invalid export ordinal'}
                        if($name -match 'dipo|cluster|primarysurface|ugmaccess') {
                            [pscustomobject]@{name=$name; rva=('0x{0:X8}' -f (U32 ($funcTable+$ord*4)))}
                        }
                    })
                }
            }
        } catch { $exportError=$_.Exception.Message }
    }
    $checksum=$null; $profile='uncertain'; $checksumError=$null
    if([IO.Path]::GetFileName($Path) -ieq 'DiPO.exe'){
        try {
            if($imageBase -ne 0x10000){throw 'Image base is different from the source reference (0x10000)'}
            $hash=[uint64]2166136261
            for($virtual=0x1E000; $virtual -lt 0x38000; $virtual+=4){
                $word=U32 (Offset ([uint32]($virtual-$imageBase)) 4)
                $hash=(($hash -bxor [uint64]$word)*[uint64]16777619) -band [uint64]4294967295
            }
            $checksum=('0x{0:X8}' -f $hash)
            switch($checksum){'0xD9E75D0D'{$profile='IHU 3.0 reference raw-file match'} '0x4971FD1F'{$profile='IHU 3.2 reference raw-file match'} default{$profile='no reference raw-file match'}}
        } catch {$checksumError=$_.Exception.Message}
    }
    [pscustomobject]@{
        name=[IO.Path]::GetFileName($Path); size=$bytes.Length
        sha256=(Get-FileHash -LiteralPath $Path -Algorithm SHA256).Hash
        machine=('0x{0:X4}' -f $machine); imageBase=('0x{0:X8}' -f $imageBase)
        subsystem=(U16 ($opt+68)); sections=$sections
        relevantExports=$exports; exportError=$exportError
        rawReferenceChecksum=$checksum; rawReferenceProfile=$profile; checksumError=$checksumError
    }
}

$dir=(Resolve-Path -LiteralPath $Folder).Path
if(-not (Test-Path -LiteralPath $dir -PathType Container)){throw 'Folder must be a directory'}
$reports=@(foreach($name in 'DiPO.exe','DipoClient.dll','GraphicsLib.dll'){
    $path=Join-Path $dir $name
    if(-not (Test-Path -LiteralPath $path -PathType Leaf)){
        [pscustomobject]@{name=$name; status='not found'}
    }else{
        try{Inspect-PE $path}catch{[pscustomobject]@{name=$name; status='cannot inspect'; error=$_.Exception.Message; sha256=(Get-FileHash -LiteralPath $path -Algorithm SHA256).Hash}}
    }
})
[pscustomobject]@{mode='offline read-only; not an installation or compatibility approval'; files=$reports} | ConvertTo-Json -Depth 7
