@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"

echo ==========================================
echo   来时路 v0.1.0 - 推送到 GitHub
echo ==========================================
echo.
echo 请先在浏览器里新建一个空的公开仓库：名称 laishilu，不要勾选 README / .gitignore / license。
echo 浏览器即将打开新建页面...
start "" "https://github.com/new?name=laishilu"
echo.
set /p GHUSER=输入你的 GitHub 用户名后回车:
if "%GHUSER%"=="" (
  echo 未输入用户名，已取消。
  pause
  exit /b 1
)

git remote remove origin >nul 2>nul
git remote add origin https://github.com/%GHUSER%/laishilu.git

echo.
echo [1/2] 推送 main 分支...
git push -u origin main
if errorlevel 1 (
  echo 推送失败：请确认仓库已创建，且已通过 Git 弹出的浏览器窗口完成登录。
  pause
  exit /b 1
)

echo.
echo [2/2] 推送 v0.1.0 标签...
git push origin v0.1.0
if errorlevel 1 (
  echo 标签推送失败，可稍后手动执行：git push origin v0.1.0
  pause
  exit /b 1
)

echo.
echo 完成！仓库地址：https://github.com/%GHUSER%/laishilu
echo 下一步：打开仓库 Releases -^> Draft a new release，选择标签 v0.1.0，
echo 上传 release\Laishilu-v0.1.0-win64.zip 和 release\SHA256SUMS.txt。
echo.
pause
