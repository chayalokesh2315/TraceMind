import unittest
from unittest.mock import patch
from microrca.mcp_repository_tools import RepositoryWorkspace


class RepositoryMCPTools(unittest.TestCase):
    @patch('microrca.mcp_repository_tools.build_repository_graph')
    @patch('microrca.mcp_repository_tools.scan_repo')
    @patch('microrca.mcp_repository_tools.fetch_repo')
    def test_scan_findings_and_service_tools(self, fetch, scan, graph):
        fetch.return_value = '/tmp/fake-repo'
        scan.return_value = {
            'files': 12, 'skipped': 2, 'languages': {'Python': 8},
            'counts': {'high': 1},
            'findings': [{'severity': 'high', 'rule': 'no-timeout'}, {'severity': 'low', 'rule': 'style'}],
        }
        graph.return_value = {
            'nodes': [
                {'id': 'api', 'name': 'api', 'dependencies': ['db'], 'dependents': []},
                {'id': 'db', 'name': 'db', 'dependencies': [], 'dependents': ['api']},
            ],
            'edges': [{'source': 'api', 'target': 'db'}],
            'discovery': 'static_repository_analysis', 'limitations': [],
        }
        ws = RepositoryWorkspace(workspace_root='workspace/test')
        with self.assertRaises(ValueError):
            ws.get_repository_findings()
        summary = ws.scan_repository('https://github.com/example/demo')
        self.assertEqual(summary['files_scanned'], 12)
        self.assertEqual(ws.get_repository_findings('high', 1)['returned'], 1)
        self.assertEqual(ws.get_service_details('api')['dependencies'], ['db'])
        deps = ws.get_service_dependencies('api')
        self.assertEqual(deps['direction'], 'caller_to_dependency')
        self.assertEqual(len(deps['dependencies']), 1)
        self.assertEqual(fetch.call_count, 1)

    def test_invalid_inputs_are_rejected(self):
        ws = RepositoryWorkspace()
        with self.assertRaises(ValueError):
            ws.scan_repository('')
        with self.assertRaises(ValueError):
            ws.get_repository_findings('critical')


if __name__ == '__main__':
    unittest.main()
