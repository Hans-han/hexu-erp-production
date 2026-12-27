import unittest
from unittest.mock import patch
from qa import jky_assistant as agent
import server

class SidebarTest(unittest.TestCase):
    def test_navigation_only(self):
        self.assertEqual(agent.preview_intent('打开批量开票'),'invoice_preview')
        self.assertEqual(agent.preview_intent('进入核价'),'pricing_preview')
        for text in ('核价这批','把这些订单批量开票','提交批量开票','不要打开核价','修改价格'):
            self.assertIsNone(agent.preview_intent(text))

    def test_sales_denied_before_model(self):
        with patch.object(agent,'access',return_value=({'role':'sales'},object())),patch.object(agent,'verify_view') as model:
            for cmd in ('跳转核价','打开批量开票','查询成本'):
                with patch.object(server,'parse_json',return_value={'message':cmd}),self.assertRaises(server.ResponseError):
                    agent.request({},'POST')
            model.assert_not_called()

    def test_model_failure_no_navigation(self):
        with patch.object(agent,'access',return_value=({'role':'admin'},None)),patch.object(server,'parse_json',return_value={'message':'打开批量开票'}),patch.object(agent,'verify_view',side_effect=server.ResponseError(503,'failed')),self.assertRaises(server.ResponseError):
            agent.request({'hexu.real_agent':(None,'')},'POST')
