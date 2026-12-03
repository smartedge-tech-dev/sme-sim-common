# ライセンス

{{display_name}} は [MIT ライセンス](https://github.com/smartedge-tech-dev/{{dist_name}}/blob/main/LICENSE) で公開しています。

Windows 実行ファイルには、サードパーティのコンポーネント（Python ランタイム、PyInstaller、および sme-sim-common を含む
{{display_name}} が依存する Python パッケージ）が同梱されています。Docker イメージがある場合は、そのベースイメージも含まれます。
これらのコンポーネントとそのライセンスの概要は
[THIRD-PARTY-NOTICES](https://github.com/smartedge-tech-dev/{{dist_name}}/blob/main/THIRD-PARTY-NOTICES) に記載しています。
ライセンス全文はビルドごとに生成される `THIRD-PARTY-LICENSES.txt` にあります。この 2 つのファイルと `LICENSE` は
実行ファイルの中（Docker イメージでは `/app`）に同梱し、各 [GitHub Release](https://github.com/smartedge-tech-dev/{{dist_name}}/releases) にも実行ファイルと並べて添付しています。
