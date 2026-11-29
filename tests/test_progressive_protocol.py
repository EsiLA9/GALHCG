"""Exercise edit/health and response bounds through the public MCP protocol."""
import json
import tempfile
import unittest
from pathlib import Path

from mcp import Client

from verification.progressive_fixture import PROJECT_ID, create_progressive_fixture


def data(result):
    return result.structured_content or json.loads(next(c.text for c in result.content if c.type == 'text'))


class ProgressiveProtocolTests(unittest.IsolatedAsyncioTestCase):
    async def test_simple_responses_use_one_json_block_and_keep_paging_credentials(self):
        with tempfile.TemporaryDirectory() as directory:
            fixture = create_progressive_fixture(Path(directory))
            async with Client(fixture.stdio_params(profile='simple'), mode='legacy', raise_exceptions=True) as client:
                query = {'project_id': PROJECT_ID, 'query': ['CipherEngine', 'KeySchedule']}
                result = await client.call_tool('graph_search', query)
                self.assertIsNone(result.structured_content)
                self.assertEqual(len(result.content), 1)
                self.assertNotIn('\n', result.content[0].text)
                search = data(result)
                self.assertNotIn('metadata_hash', search)
                self.assertNotIn('effective_query', search)
                self.assertEqual(search['scope_result'], {'status': 'matches'})
                self.assertEqual(search['unqueried_domains'], ['path', 'source'])

                first = data(await client.call_tool('graph_search', {**query, 'limit': 1}))
                second = data(await client.call_tool('graph_search', first['continuation']['arguments']))
                self.assertIsNone(second['next_offset'])
                self.assertEqual(first['metadata_hash'], second['metadata_hash'])
                self.assertEqual(first['revision'], second['revision'])
                self.assertNotEqual(first['results'][0]['id'], second['results'][0]['id'])

                preview = data(await client.call_tool('graph_read', {
                    'project_id': PROJECT_ID, 'path': 'src/core.py', 'line_count': 1,
                }))
                self.assertTrue(preview['version_token'])
                self.assertTrue(preview['index_status']['indexed'])
                self.assertNotIn('index_status', preview['source'])
                self.assertNotIn('effective_scope', preview)

                invalid = await client.call_tool('graph_search', {**query, 'limit': 1000})
                self.assertTrue(invalid.is_error)
                self.assertNotIn('1000', invalid.content[0].text)
                self.assertNotIn('https://', invalid.content[0].text)
                self.assertEqual(data(invalid)['errors'][0]['field'], 'limit')

    async def test_uncontained_historical_concept_remains_discoverable_and_filter_is_explicit(self):
        with tempfile.TemporaryDirectory() as directory:
            fixture = create_progressive_fixture(Path(directory))
            created = fixture.index.update_map(PROJECT_ID, upsert_nodes=[{
                'id': 'concept:orphan-history', 'type': 'Concept', 'name': 'History Entry',
                'summary': 'A saved historical concept without a structure parent.',
                'state': 'tentative', 'lifecycle': 'historical'}])
            self.assertTrue(created['ok'], created)
            async with Client(fixture.stdio_params(profile='simple'), mode='legacy', raise_exceptions=True) as client:
                snapshot = fixture.state_snapshot()
                project = data(await client.call_tool('graph_project', {'project_id': PROJECT_ID, 'expand': True, 'catalog_limit': 32}))
                orphan = next(node for node in project['semantic_catalog']['nodes'] if node['id'] == 'concept:orphan-history')
                self.assertEqual(orphan['lifecycle'], 'historical')
                self.assertFalse(orphan['has_contains_parent'])
                search = data(await client.call_tool('graph_search', {'project_id': PROJECT_ID, 'query': 'History Entry'}))
                self.assertEqual(search['results'][0]['lifecycle'], 'historical')
                filtered = data(await client.call_tool('graph_search', {'project_id': PROJECT_ID, 'query': 'History Entry', 'lifecycles': ['implemented']}))
                self.assertTrue(filtered['complete'])
                self.assertEqual(filtered['total'], 0)
                self.assertEqual(filtered['scope_result']['status'], 'scoped_miss')
                self.assertEqual(filtered['unqueried_domains'], ['path', 'source'])
                self.assertEqual(fixture.state_snapshot(), snapshot)

    async def test_large_project_page_reports_budget_and_can_be_retried_without_loss(self):
        with tempfile.TemporaryDirectory() as directory:
            fixture = create_progressive_fixture(Path(directory))
            nodes = [{'id': f'module:wide-{number:02}', 'type': 'Module',
                      'name': f'AAA{number:02}', 'summary': '界' * 500, 'state': 'tentative'}
                     for number in range(32)]
            for offset in (0, 16):
                self.assertTrue(fixture.index.update_map(PROJECT_ID, upsert_nodes=nodes[offset:offset + 16])['ok'])
            from project_preview.map_ids import managed_edge_id
            with fixture.store._connection() as connection:
                for node in nodes:
                    source = f'project:{PROJECT_ID}'
                    connection.execute(
                        'INSERT INTO map_edges(edge_id,project_id,source_id,relation,target_id,managed,created_at,updated_at) VALUES (?,?,?,?,?,1,?,?)',
                        (managed_edge_id(PROJECT_ID, 'contains', source, node['id']), PROJECT_ID,
                         source, 'contains', node['id'], 'fixture', 'fixture'))
            async with Client(fixture.stdio_params(profile='simple'), mode='legacy', raise_exceptions=True) as client:
                snapshot = fixture.state_snapshot()
                large = data(await client.call_tool('graph_project', {'project_id': PROJECT_ID, 'module_limit': 32}))
                self.assertEqual(large['error'], 'output_budget')
                self.assertFalse(large['complete'])
                self.assertTrue(large['truncated'])
                self.assertNotIn('next_cursor', large)
                small = data(await client.call_tool('graph_project', {'project_id': PROJECT_ID, 'module_limit': 8}))
                self.assertTrue(small['ok'], small)
                seen = {module['id'] for module in small['modules']}
                while small['module_page'].get('continuation'):
                    continuation = small['module_page']['continuation']
                    small = data(await client.call_tool(continuation['tool'], continuation['arguments']))
                    self.assertTrue(small['ok'], small)
                    seen.update(module['id'] for module in small['modules'])
                self.assertEqual(len(seen), 41)
                self.assertEqual(fixture.state_snapshot(), snapshot)

    async def test_public_patch_preserves_evidence_and_requires_explicit_revision_commit(self):
        with tempfile.TemporaryDirectory() as directory:
            fixture = create_progressive_fixture(Path(directory))
            async with Client(fixture.stdio_params(profile='simple'), mode='legacy', raise_exceptions=True) as client:
                before = fixture.index.context(PROJECT_ID, 'concept:cipher-engine', neighbor_limit=0)
                snapshot = fixture.state_snapshot()
                changes = [{'op': 'patch_node', 'id': 'concept:cipher-engine', 'fields': {'aliases': ['cipher entry']}}]
                plan = data(await client.call_tool('graph_edit', {'project_id': PROJECT_ID, 'changes': changes}))
                self.assertTrue(plan['ok'], plan)
                self.assertIsNone(plan['commit'])
                self.assertEqual(fixture.state_snapshot(), snapshot)
                health = data(await client.call_tool('graph_health', {'project_id': PROJECT_ID}))
                self.assertTrue(health['ok'], health)
                self.assertTrue(health['read_only'])
                self.assertEqual(fixture.state_snapshot(), snapshot)
                missing_guard = data(await client.call_tool('graph_edit', {'project_id': PROJECT_ID, 'changes': changes, 'phase': 'apply'}))
                self.assertEqual(missing_guard['error'], 'expected_revision_required')
                committed = data(await client.call_tool('graph_edit', {'project_id': PROJECT_ID, 'changes': changes, 'phase': 'apply', 'expected_revision': plan['expected_revision']}))
                self.assertTrue(committed['ok'], committed)
                self.assertTrue(committed['commit']['committed'])
                after = fixture.index.context(PROJECT_ID, 'concept:cipher-engine', neighbor_limit=0)
                self.assertEqual(after['node']['summary'], before['node']['summary'])
                self.assertEqual(after['node']['state'], before['node']['state'])
                claims = lambda items: [{'path': item['path'], 'version_token': item['version_token']} for item in items]
                self.assertEqual(claims(after['evidence']), claims(before['evidence']))
                self.assertEqual(after['node']['aliases'], ['cipher entry'])
                repeat = data(await client.call_tool('graph_edit', {'project_id': PROJECT_ID, 'changes': changes, 'phase': 'apply', 'expected_revision': plan['expected_revision']}))
                self.assertEqual(repeat['error'], 'map_revision_conflict')
                self.assertEqual(fixture.index.context(PROJECT_ID, 'concept:cipher-engine')['node']['aliases'], ['cipher entry'])
                null_patch = data(await client.call_tool('graph_edit', {'project_id': PROJECT_ID, 'changes': [{'op': 'patch_node', 'id': 'concept:cipher-engine', 'fields': {'summary': None}}]}))
                self.assertFalse(null_patch['ok'])
                self.assertTrue(null_patch['errors_complete'])
                incompatible = data(await client.call_tool('graph_health', {'project_id': PROJECT_ID, 'check': 'summary', 'options': {'path': 'src/core.py'}}))
                self.assertEqual(incompatible['error'], 'invalid_input')


if __name__ == '__main__':
    unittest.main()
