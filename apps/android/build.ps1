[CmdletBinding()]
param([switch]$Prepare)
$ErrorActionPreference = 'Stop'
Set-Location $PSScriptRoot
$sdk = if ($env:ANDROID_HOME) { $env:ANDROID_HOME } else { "$env:LOCALAPPDATA\Android\Sdk" }
$tools = "$sdk\build-tools\34.0.0"
$platform = "$sdk\platforms\android-34\android.jar"
$framework = "$sdk\platforms\android-34\framework.aidl"
function Check-Result {
    if ($LASTEXITCODE) { throw "前一步失败，退出码 $LASTEXITCODE" }
}
foreach ($file in $platform,$framework,"$tools\aapt2.exe","$tools\aidl.exe","$tools\zipalign.exe","$tools\apksigner.bat") {
    if (!(Test-Path -LiteralPath $file)) { throw "找不到 $file，请检查 ANDROID_HOME 和 Android SDK 34。" }
}
foreach ($tool in 'java','javac','jar','keytool','python') {
    Get-Command $tool -ErrorAction Stop | Out-Null
}
New-Item -ItemType Directory -Force build,build/classes,build/generated,build/dex,dist,.local | Out-Null
if ($Prepare) {
    & python -E -B -X utf8 tools/fetch.py
    Check-Result
    & python -E -B -X utf8 tools/resources.py
    Check-Result
    & python -E -B -X utf8 tools/mobile_model.py
    Check-Result
}
if (!(Test-Path build/classes.jar) -or !(Test-Path build/r8.jar)) {
    throw '缺少构建依赖。按 README.md 安装 Python 依赖，再运行 ./build.ps1 -Prepare。'
}
& "$tools\aapt2.exe" compile --dir res -o build/res.zip
Check-Result
& "$tools\aapt2.exe" link -o build/resources.apk -I $platform --manifest AndroidManifest.xml --java build/generated build/res.zip
Check-Result
foreach ($iface in 'ICancel','IInference') {
    & "$tools\aidl.exe" "-p$framework" -Isrc -obuild/generated "src/app/etra/$iface.aidl"
    Check-Result
}
$src = @(Get-ChildItem -Path src,build/generated -File -Recurse -Filter '*.java' | ForEach-Object FullName)
& javac '-J-Dfile.encoding=UTF-8' -encoding UTF-8 -Xlint:-options -source 8 -target 8 -bootclasspath "$platform;$tools\core-lambda-stubs.jar" -cp build/classes.jar -d build/classes @src
Check-Result
& jar cf build/etra.jar -C build/classes .
Check-Result
& java -cp build/r8.jar com.android.tools.r8.D8 --min-api 26 --release --lib $platform --output build/dex build/etra.jar build/classes.jar
Check-Result
& python -E -B tools/package_apk.py
Check-Result
& "$tools\zipalign.exe" -f 4 build/unpacked.apk build/aligned.apk
Check-Result
# A project-local debug identity keeps test builds separate from release keys.
$keystore = '.local\debug.keystore'
if (!(Test-Path -LiteralPath $keystore)) {
    & keytool -genkeypair -keystore $keystore -alias androiddebugkey -storepass android -keypass android -dname 'CN=Android Debug,O=Android,C=US' -keyalg RSA -keysize 2048 -validity 10000
    Check-Result
}
$apk = "dist\etra-0.5.2-test.apk"
& "$tools\apksigner.bat" sign --ks $keystore --ks-key-alias androiddebugkey --ks-pass pass:android --key-pass pass:android --out $apk build/aligned.apk
Check-Result
& "$tools\apksigner.bat" verify --verbose $apk
Check-Result
& "$tools\zipalign.exe" -c 4 $apk
Check-Result
Get-Item $apk | Format-Table FullName,Length
Get-FileHash $apk -Algorithm SHA256 | Format-List Hash
