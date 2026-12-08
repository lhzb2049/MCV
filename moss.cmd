@echo off
rem MOSS-Lite CLI 启动器（dsh 终端友好）
rem 用法：moss "统计沙箱里的文件" / moss --memory / moss --forget 3
python -m core.main %*
