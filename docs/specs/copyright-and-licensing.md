# 版权与开源许可 SPEC

## 许可证与署名

- 本看板采用 MIT License，根目录的 [LICENSE](../../LICENSE) 保留完整许可条款和版权声明。向他人分发源码或其主要部分时，随附版权声明及许可条款。
- [NOTICE](../../NOTICE) 记录看板版权、与 Nexent 的关系及运行时组件。引入第三方代码、资源或依赖时，保留原许可证与署名，并按实际分发内容更新 NOTICE。普通镜像和离线镜像均把看板的 LICENSE 和 NOTICE 放在 `/app/`。分发镜像时也要保留所用运行时组件各自要求的许可证和声明。

## 源码版权头

自研源码和部署文件新增或修改时，使用与 Nexent 一致的版权头。`2025` 为沿用的起始年份，新增或修改文件的结束年份使用当年。已有源码的版权头无需按年集中改写，第三方文件保留原署名。

```text
Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
```

| 文件 | 注释格式与位置 |
| --- | --- |
| Python、Shell | `#`，在文件开头，已有 shebang 或编码声明时紧接其后 |
| JavaScript、TypeScript（含 `.mjs`） | `//`，在文件开头，已有 shebang 时紧接其后 |
| SQL | `--`，在文件开头 |
| CSS | `/* … */`，在文件开头 |
| HTML、SVG | `<!-- … -->`，在文件开头，已有 doctype 或 XML 声明时紧接其后 |
| Dockerfile、Compose YAML、systemd 单元 | `#`，在文件开头，已有 Dockerfile 解析指令时紧接其后 |

JSON 保持合法语法，通过 `package.json` 的 `license` 字段记录 SPDX 标识 `MIT`。生成物、依赖副本和运行数据沿用来源的许可和署名。

## 提交前检查

1. 检查 `git diff --check`，并核对新增和修改文件的版权头内容、注释格式及位置。
2. 检查 README 的 LICENSE、NOTICE 及本规范链接。核对 `package.json` 的许可标识与根目录 LICENSE 一致。
3. 修改镜像打包时，确认普通和离线 Dockerfile 都将 LICENSE 与 NOTICE 加入镜像。若新增第三方内容，按实际分发的组件核对随附声明。

参考 [Nexent LICENSE](https://github.com/ModelEngine-Group/nexent/blob/develop/LICENSE)、[Nexent NOTICE](https://github.com/ModelEngine-Group/nexent/blob/develop/NOTICE) 和 [Nexent 源码规范](https://github.com/ModelEngine-Group/nexent/blob/develop/AGENTS.md)。
