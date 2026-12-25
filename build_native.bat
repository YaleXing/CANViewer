@echo off
rem 编译 Rust 加速模块，把产物拷成 canview\_rust.pyd
cd /d %~dp0
cargo build --release --manifest-path native\Cargo.toml
if errorlevel 1 exit /b 1
copy /Y native\target\release\_rust.dll canview\_rust.pyd
