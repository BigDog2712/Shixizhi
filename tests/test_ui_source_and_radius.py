# -*- coding: utf-8 -*-
"""题头来源标签（缺地区不再显示问号）与材料图片圆角的静态回归测试。"""
import pathlib
import re
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
APP_JS = ROOT / "static" / "app.js"
STYLE_CSS = ROOT / "static" / "style.css"


class SrcLabelTest(unittest.TestCase):
    def test_helper_defined(self):
        js = APP_JS.read_text(encoding="utf-8")
        self.assertIn("const srcLabel = (o) => [o && o.region, o && o.year]", js)
        self.assertIn("|| '来源未标注'", js)

    def test_no_question_mark_fallback(self):
        js = APP_JS.read_text(encoding="utf-8")
        self.assertNotIn("c.region || '?'", js)
        self.assertNotIn("${esc(c.region)} ${esc(c.year)}", js)
        self.assertNotIn("${esc(r.region)} ${esc(r.year)}", js)
        # 练习页、回看卡、真题详情、疑点列表四处都用同一口径
        self.assertGreaterEqual(js.count("${esc(srcLabel(c))}"), 3)
        self.assertEqual(js.count("${esc(srcLabel(r))}"), 1)


class MaterialImageRadiusTest(unittest.TestCase):
    def test_material_image_rounded_but_tex_not(self):
        css = STYLE_CSS.read_text(encoding="utf-8")
        self.assertIn(".material img:not([flag=\"tex\"]){border-radius:var(--radius)}", css)
        # 行内公式图仍保持零圆角
        self.assertIn("img[flag=\"tex\"]{padding:0;border:0;background:transparent;border-radius:0}", css)

    def test_build_is_c(self):
        html = (ROOT / "static" / "index.html").read_text(encoding="utf-8")
        meta = re.search(r'<meta name="kg-app-ver" content="([^"]+)">', html).group(1)
        self.assertEqual(meta, "shixizhi-1.0.0-preview.20261230f")
        self.assertEqual(set(re.findall(r"\?v=([0-9A-Za-z._-]+)", html)), {meta})


if __name__ == "__main__":
    unittest.main()
