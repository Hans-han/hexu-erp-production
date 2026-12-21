import unittest

from gateway_preflight import missing, ROUTES


class Gateway(unittest.TestCase):
    def test_staged_and_activated_features(self):
        site='map "$request_method:$uri" $hx_block { default 1; ~^GET: 0; "POST:/api/login" 0; %s }'
        paths=ROUTES['staff']+ROUTES['plan']
        self.assertEqual(missing(site%'# "POST:/api/staff" 0;\n',('staff','plan')),list(paths))
        result=site%''.join(f'"POST:{p}" 0;' for p in paths)
        self.assertEqual(missing(result,('staff','plan')),[])
        self.assertEqual(missing(result,('feishu',)),list(ROUTES['feishu']))
        for raw in (result+result,result.replace('default 1','default 0'),site%'~^POST: 0;', ''):
            with self.assertRaises(ValueError):
                missing(raw,('staff',))
