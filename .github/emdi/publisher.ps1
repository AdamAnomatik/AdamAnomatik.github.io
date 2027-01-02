param([Parameter(Mandatory)][string]$Path,[Parameter(Mandatory)][string]$Pin)
$ErrorActionPreference='Stop'
if(!$IsWindows){throw 'Windows trust provider required'}
$signature=Get-AuthenticodeSignature -LiteralPath $Path
if($Pin -eq 'unsigned'){
    if($signature.Status -ne 'NotSigned'){throw 'Signed or invalid image without registered publisher'}
}else{
    if($signature.Status -ne 'Valid'){throw 'Invalid Authenticode chain'}
    $actual=$signature.SignerCertificate.GetCertHashString([Security.Cryptography.HashAlgorithmName]::SHA256)
    if($actual -ne $Pin){throw 'Unexpected Authenticode publisher'}
}
