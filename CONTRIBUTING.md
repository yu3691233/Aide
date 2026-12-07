# 参与开发

先阅读 [README](README.md) 和 [AGENTS.md](AGENTS.md)。提交问题时说明 AideLink 版本、Windows 版本与架构、使用 EXE 还是源码、复现步骤及实际结果。

本地开发使用 Python 3.12 x64，安装 `requirements-dev.txt`。运行时依赖统一由 `server/requirements.lock` 固定，`server/requirements.txt` 引用它。修改依赖需同时验证安装版内置运行时，不能只证明开发机已有依赖可用。

测试请设置临时 `AIDELINK_DATA_DIR`、`AIDELINK_TESTING=1` 和 `PYTHONPATH=server`，避免读取自己的配置或触发导入时后台任务。`AIDELINK_TESTING` 不会绕过接口鉴权。按改动风险执行相关测试，提交前执行 [测试入口](scripts/README.md) 中的回归检查。CI 失败应保留诊断信息并修复，不将失败改成成功。

Pull Request 请说明解决的问题、最终行为及验证结果。保持修改集中，保留现有功能和用户数据。不要提交密钥、个人路径、私有地址、数据库、日志、截图、APK 或构建产物。安全问题按 [SECURITY.md](SECURITY.md) 私下报告。
