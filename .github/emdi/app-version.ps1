param(
    [Parameter(Mandatory)][string]$Path,
    [Parameter(Mandatory)][string]$Expected,
    [Parameter(Mandatory)][string]$App
)
$ErrorActionPreference='Stop'
if(!$IsWindows){throw 'Windows version provider required'}
$info=[Diagnostics.FileVersionInfo]::GetVersionInfo($Path)
$version=$info.ProductVersion.Split('+')[0] -creplace '\A([0-9]+\.[0-9]+\.[0-9]+)\.0\z','$1'
if($App -ceq 'emdiengine' -and $version -ceq '1.0 RC'){
    if($info.FileVersion -cnotmatch '\AW([1-9][0-9]*)-[0-9a-fA-F]{10}\z'){throw 'Unknown editor build'}
    $version='1.0.0-rc.'+$Matches[1]
}
if($version -cne $Expected){throw 'The application version does not match the release tag.'}
