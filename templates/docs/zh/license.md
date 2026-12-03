# 许可证

{{display_name}} 以 [MIT 许可证](https://github.com/smartedge-tech-dev/{{dist_name}}/blob/main/LICENSE) 发布。

Windows 可执行文件内附带第三方组件（Python 运行时、PyInstaller 以及 {{display_name}} 依赖的 Python 包，包括 sme-sim-common）；
如有 Docker 镜像，其中还包含基础镜像。这些组件及其许可证的概要列在
[THIRD-PARTY-NOTICES](https://github.com/smartedge-tech-dev/{{dist_name}}/blob/main/THIRD-PARTY-NOTICES) 中。
许可证全文在每次构建时生成的 `THIRD-PARTY-LICENSES.txt` 中。这两个文件和 `LICENSE` 都包含在可执行文件内（Docker 镜像中位于 `/app`），
并随每个 [GitHub Release](https://github.com/smartedge-tech-dev/{{dist_name}}/releases) 与可执行文件一同附带。
