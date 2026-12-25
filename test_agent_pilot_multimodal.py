import base64
from contextlib import closing
import io
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import zipfile

import agent_pilot_key as keys
import agent_pilot_files as files
from qa.accept_http import HTTP
from qa.agent_pilot_demo import seed
import server

PNG="iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+jPbcAAAAASUVORK5CYII="


def fixture(extra=None):
    stream=io.BytesIO()
    with zipfile.ZipFile(stream,"w",zipfile.ZIP_DEFLATED) as z:
        z.writestr("xl/workbook.xml",'<workbook xmlns:r="urn:rel"><sheets><sheet r:id="s1"/></sheets></workbook>')
        z.writestr("xl/_rels/workbook.xml.rels",'<Relationships><Relationship Id="s1" Type="t/worksheet" Target="worksheets/sheet1.xml"/></Relationships>')
        z.writestr("xl/worksheets/sheet1.xml",'''
<worksheet><sheetData>
<row r="1"><c r="A1" t="inlineStr"><is><t>货号</t></is></c><c r="B1" t="inlineStr"><is><t>数量</t></is></c><c r="C1" t="inlineStr"><is><t>内部成本</t></is></c></row>
<row r="2"><c r="A2" t="inlineStr"><is><t>0001</t></is></c><c r="B2"><v>2.5</v></c><c r="C2"><v>23746</v></c></row>
<row r="3"><c r="A3" t="inlineStr"><is><t>0002</t></is></c><c r="B3"><v>3</v></c><c r="C3"><v>9981</v></c></row>
<row r="4"><c r="A4" t="inlineStr"><is><t>0003</t></is></c><c r="B4"><f>SUM(B2:B3)</f><v>5.5</v></c></row>
</sheetData></worksheet>''')
        if extra:
            z.writestr(extra,"test")
    return stream.getvalue()


class Multimodal(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        settings=dict(ERP_DEMO="1",ERP_DB=str(Path(tmp.name)/"test.sqlite"),
                      ERP_AGENT_PILOT="1",ERP_AGENT_PILOT_LIVE="1")
        env=patch.dict(os.environ,settings,clear=True)
        env.start()
        self.addCleanup(env.stop)
        server.initialize()
        with closing(server.connect()) as db,db:
            seed(db,"fixture_password")
        self.admin=HTTP("pair")
        self.sales=HTTP("pair")
        self.addCleanup(self.admin.close)
        self.addCleanup(self.sales.close)
        self.admin.call("/api/login",{"demo":True})
        self.sales.call("/api/login",{"username":"pilot-sales","password":"fixture_password"})
        key_state=patch.multiple(keys,_mode="override",_override=None,_verified=False,_version=0)
        key_state.start()
        self.addCleanup(key_state.stop)

    def test_sales_excel_only_visible_columns_and_exact_aggregation(self):
        encoded=base64.b64encode(fixture()).decode()
        value=self.sales.call(files.API,{"filename":"test.xlsx","base64":encoded})
        self.assertEqual(value["card"]["columns"],["货号","数量"])
        self.assertEqual(value["card"]["rows"],[["0001","2.5"],["0002","3"],["0003",None]])
        metrics=dict(value["card"]["metrics"])
        self.assertEqual(metrics["数量合计（仅有效行）"],"5.5")
        self.assertEqual(metrics["数量缺失或无效"],1)
        self.assertEqual(metrics["未展示列"],1)
        admin=self.admin.call(files.API,{"filename":"test.xlsx","base64":encoded})
        self.assertEqual(admin["card"]["rows"][0][2],"23746")
        self.sales.call(files.API,{"filename":"test.xlsx","base64":encoded},use_csrf=False,expected=403)
        dangerous=base64.b64encode(fixture("xl/externalLinks/externalLink1.xml")).decode()
        self.sales.call(files.API,{"filename":"test.xlsx","base64":dangerous},expected=400)

    def test_image_preview_and_local_ocr_only(self):
        with patch("wechat_intake._ocr",return_value="DEMO ORDER\n12 ITEMS") as ocr:
            result=self.sales.call(files.API,{"filename":"receipt.png","base64":PNG})
            self.assertEqual(result["image"]["mime"],"image/png")
            self.assertEqual(result["card"]["rows"],[[1,"DEMO ORDER"],[2,"12 ITEMS"]])
            ocr.assert_called_once()
        self.sales.call(files.API,{"filename":"receipt.jpg","base64":PNG},expected=400)

    def test_only_admin_can_rotate_test_or_disable_key(self):
        value="sk-example-synthetic-secret-0123456789"
        self.sales.call(keys.API,{"action":"status"},expected=403)
        self.sales.call(keys.API,{"action":"save","key":value},expected=403)
        self.admin.call(keys.API,{"action":"save","key":value},use_csrf=False,expected=403)
        state=self.admin.call(keys.API,{"action":"save","key":value})
        self.assertTrue(state["configured"])
        self.assertNotIn(value,str(state))
        with patch.object(keys,"probe",return_value=True) as probe:
            state=self.admin.call(keys.API,{"action":"test"})
            self.assertTrue(state["verified"])
            probe.assert_called_once_with(value)
        self.assertEqual(keys.credential(),value)
        state=self.admin.call(keys.API,{"action":"remove"})
        self.assertFalse(state["configured"])
        self.assertIsNone(keys.credential())


if __name__=="__main__":
    unittest.main()
