# 森拓实业官网（Centor）

`Yongchun Centor Trading Co., Ltd` 的一次性餐具 B2B 英文官网，纯静态，部署在 GitHub Pages
（main 分支），绑定 `www.centorindustry.com`。

## 网站怎么组成

- 所有页面都由 `scripts/build_catalog.py` 产生（Python 标准库，不装套件）：
  首页、`/products/`、`/category/<slug>/`、`/product/<slug>/`、`/about/`、`/contact/`、
  `/articles/`、`404.html`、`sitemap.xml`、`robots.txt`。
  **文字与版面要改产生器，不要直接改产出的 HTML**——下次建置会被覆盖。
- 样式在 `assets/css/`：`design-system.css`（颜色变量）、`intro.css`（页首页尾、首页、关于页）、
  `catalog.css`（产品与文章页）。改颜色只改变数。
- 内容：`content/products/*.md`、`content/articles/*.md`、`content/settings/company.yml`，
  由后台（Sveltia CMS，`admin/`）维护，栏位契约见 `docs/商品內容整理規則.md`。
- 工厂页面：`content/settings/factory.yml`（后台「工厂页面」）；`/factory/` 与关于页的 FACTORY 区块共用这份标题、简介、影片、封面与正文。导航顺序：Home、Factory、Products、About、Contact、Articles。
- 分类清单：`scripts/data/categories.json`（唯一来源）。改完执行
  `python scripts/gen_cms_options.py` 把选项同步到 `admin/config.yml`。
- 图片：`assets/uploads/`；卡片缩图由 `scripts/make_thumbs.py` 产生到 `assets/thumbs/`。
- 工厂影片与封面：路径写在 `content/settings/factory.yml`（目前是 `assets/video/factory-tour.mp4` 与 `factory-tour-poster.jpg`）；后台「工厂页面」可换。首页不再显示工厂区块，`/factory/` 显示 `videos` 清单里的全部影片（关于页只显示第一支），共用的还有标题、简介与正文。
- 品牌图示：`scripts/make_icons.py` 产生 `logo.png`、`favicon.ico`、`icon-96/192.png`、
  `apple-touch-icon.png`（全部用程序画，不依赖设计档）。
- 公司资料（名称、邮箱、电话、地址）只在 `content/settings/company.yml`，页首页尾与
  `/contact/` 都从这份读取；后台「公司资料」可改，不需要动程序。

## 分支

修改直接提交并推送到 `main`，不用另开分支、也不用开 PR（推上 main 就会上线）。
CI（`.github/workflows/build-catalog.yml`）会在 `content/`、`assets/`、`scripts/` 变动时
重建并提交产出。

## 改东西时的规矩

- **语言分工**：网站前台一律英文；后台栏位标签与提示一律简体中文。
- **不要编造事实**：电话、邮箱、地址、认证、产能、客户名单都要有来源；没有就留空，
  页面会自动隐藏该栏位（公司资料的空值不会显示成假链接）。
- 后台字段必须与产生器读取的字段一致：`name`、`category`、`images`、`summary`、`specs`、
  `packaging`、`moq`、`body`、`published`、`featured`。
- 新增分类：改 `scripts/data/categories.json` → 跑 `gen_cms_options.py` → 重新建置；
  分类页、导览下拉、页尾链接都会自动出现。
- 产品列表在 `/products/`（全部商品＋分类筛选），分类页只列该分类；首页先显示 Featured products，再显示分类卡。
- 产品网址来自英文名称（`{{fields.name}}`），上架后不要随意改名；文章网址是
  「日期＋短码」，标题可改。
- 目前站上有 8 个示例商品；13 个分类中另有 5 个（Aluminum Foil Containers、Cutlery Kits、Disposable Gloves、Plastic Tablecloths、Paper Napkins）还没有商品，分类页会显示询价空白状态，后台新增商品后自动出现。

## 部署与后台

登录用 Sveltia CMS Additions（Cloudflare Worker）；换域名后要把新域名加进
Worker 的 Allowed Domains，否则后台会显示「无法连接 Sveltia CMS Additions」。
细节见 `docs/後台部署設定.md`。
