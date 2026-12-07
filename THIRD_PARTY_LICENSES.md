# Third-Party Licenses

AideLink 本身使用 Apache-2.0。以下组件保留各自许可证；发布时应连同许可证文件一起分发。

## 当前随包组件

| 组件 | 来源 / 版本 | 随包许可证位置 |
|---|---|---|
| CPython Windows Embeddable Runtime | Python 官方发行版，当前构建默认 3.12.10 | `runtime/LICENSE.txt` |
| Tcl/Tk 与 Tkinter | 与完整 Python 3.12.10 x64 一致的组件 | Python 许可证及 `runtime/tcl/` 中的许可文本 |
| Python 运行依赖 | `server/requirements.lock`；包括 Flask、Pillow、Paramiko 等及传递依赖 | `runtime/Lib/site-packages/*dist-info/` 中原有的 LICENSE / COPYING / licenses 文件和 METADATA |
| qrcodejs | davidshimjs/qrcodejs 1.0.0，MIT | `server/static/vendor/qrcodejs/LICENSE`；固定文件来源及 SHA256 见同目录 `SOURCE.md` |

构建时保留上述依赖元数据及许可证，不将整个 site-packages 的许可声明替换成本项目许可证。运行依赖的版本清单来自锁文件，实际安装结果还记录在构建清单中。首次公开发布前仍需审核完整的第三方许可清单。可选外部工具和用户自行配置的第三方服务遵循各自条款。

## 历史组件

---

## slopus/happy

- **Source**: <https://github.com/slopus/happy>
- **License**: MIT License
- **Status**: 已从当前仓库删除，不再作为 vendored 依赖维护。

说明：后续如果需要，可按需参考 happy 的部分设计或实现思路，但不要默认恢复整个项目，也不要在文档中把它写成当前存在的依赖路径。

---

## 维护原则

- 当前实际引入的第三方代码才需要在这里登记位置和许可证全文路径。
- 已删除项目只保留简短历史说明，避免误导后续 Agent。
