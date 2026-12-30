import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import us_bot_commands


class TestUSBotCommands(unittest.IsolatedAsyncioTestCase):

    def test_usmode_on(self):
        state, msg = us_bot_commands.handle_usmode_command('on', current_enabled=False)
        self.assertTrue(state)
        self.assertIn('ENABLED', msg)
        self.assertIn('Direct USD-to-Card', msg)

    def test_usmode_off(self):
        state, msg = us_bot_commands.handle_usmode_command('  OFF  ', current_enabled=True)
        self.assertFalse(state)
        self.assertIn('DISABLED', msg)

    def test_usmode_preserves_state_on_unknown_arg(self):
        state, msg = us_bot_commands.handle_usmode_command('foo', current_enabled=True)
        self.assertTrue(state)
        self.assertIn('ENABLED', msg)
        state2, msg2 = us_bot_commands.handle_usmode_command('', current_enabled=False)
        self.assertFalse(state2)
        self.assertIn('DISABLED', msg2)

    def test_uscalc_valid_usd(self):
        with patch.object(us_bot_commands.calc, 'compare_usd_card_payouts', return_value='report') as mock_calc:
            with patch.object(us_bot_commands.calc, 'format_payout_summary_html', return_value='<b>ok</b>'):
                res = us_bot_commands.handle_uscalc_command('100', default_rate=510.0)
                self.assertEqual(res, '<b>ok</b>')
                mock_calc.assert_called_once_with(100.0, target_currency='USD_CARD', usd_kzt_rate=510.0)

    def test_uscalc_valid_kzt(self):
        with patch.object(us_bot_commands.calc, 'compare_usd_card_payouts', return_value='report') as mock_calc:
            with patch.object(us_bot_commands.calc, 'format_payout_summary_html', return_value='kzt_html'):
                res = us_bot_commands.handle_uscalc_command('250 kzt', default_rate=500.0)
                self.assertEqual(res, 'kzt_html')
                mock_calc.assert_called_once_with(250.0, target_currency='KZT_CARD', usd_kzt_rate=500.0)

    def test_uscalc_missing_args(self):
        self.assertIn('Usage', us_bot_commands.handle_uscalc_command(''))

    def test_uscalc_invalid_amount(self):
        self.assertIn('Invalid amount', us_bot_commands.handle_uscalc_command('abc'))

    def test_uscalc_calculation_error_escaped(self):
        with patch.object(us_bot_commands.calc, 'compare_usd_card_payouts', side_effect=ValueError('<bad>')):
            res = us_bot_commands.handle_uscalc_command('100')
            self.assertIn('Calculation error:', res)
            self.assertIn('&lt;bad&gt;', res)

    def test_uspayouts_summary(self):
        mock_store = MagicMock()
        mock_store.format_summary_html.return_value = 'summary'
        self.assertEqual(us_bot_commands.handle_uspayouts_command('', store=mock_store), 'summary')

    def test_uspayouts_add_valid(self):
        mock_store = MagicMock()
        mock_store.create_deal.return_value = SimpleNamespace(client_name='A&B', id=7)
        res = us_bot_commands.handle_uspayouts_command('add A&B | proj | 100 | Wise', store=mock_store)
        self.assertIn('Deal added', res)
        self.assertIn('A&amp;B', res)
        self.assertIn('ID: 7', res)
        mock_store.create_deal.assert_called_once_with(
            client_name='A&B',
            project_title='proj',
            gross_usd=100.0,
            payout_rail='Wise',
        )

    def test_uspayouts_add_malformed(self):
        mock_store = MagicMock()
        res = us_bot_commands.handle_uspayouts_command('add wrong', store=mock_store)
        self.assertIn('Usage', res)

    def test_uspayouts_stage_update_and_usage(self):
        mock_store = MagicMock()
        self.assertIn('Usage', us_bot_commands.handle_uspayouts_command('stage 1', store=mock_store))
        res = us_bot_commands.handle_uspayouts_command('stage 3 paid', store=mock_store)
        self.assertIn('Deal 3 updated to stage', res)
        self.assertIn('<b>paid</b>', res)
        mock_store.update_stage.assert_called_once_with(3, 'paid')

    def test_uspayouts_unknown_command(self):
        mock_store = MagicMock()
        res = us_bot_commands.handle_uspayouts_command('unknown', store=mock_store)
        self.assertIn('Unknown /uspayouts command.', res)

    def test_uspitch_dict_input(self):
        data = {'title': 'T', 'text': 'desc', 'company': 'C', 'contact': 'bob', 'budget_usd': 500, 'stack': ['python']}
        with patch.object(us_bot_commands, 'compose_us_outreach', return_value={'pack': 1}) as mock_compose:
            with patch.object(us_bot_commands, 'format_us_outreach_html', return_value='<b>pitch</b>'):
                res = us_bot_commands.handle_uspitch_command(data, developer_name='Sam')
                self.assertEqual(res, '<b>pitch</b>')
                mock_compose.assert_called_once_with(
                    title='T',
                    text='desc',
                    company='C',
                    contact='bob',
                    budget_usd=500,
                    stack=['python'],
                    developer_name='Sam',
                )

    def test_uspitch_object_input(self):
        lead = SimpleNamespace(title='Bot Build', company='Acme', budget_usd=800)
        with patch.object(us_bot_commands, 'compose_us_outreach', return_value={'pack': 2}):
            with patch.object(us_bot_commands, 'format_us_outreach_html', return_value='<b>obj_pitch</b>'):
                self.assertEqual(us_bot_commands.handle_uspitch_command(lead), '<b>obj_pitch</b>')

    def test_uspitch_error_escaped(self):
        with patch.object(us_bot_commands, 'compose_us_outreach', side_effect=RuntimeError('<err>')):
            res = us_bot_commands.handle_uspitch_command({'title': 'x'})
            self.assertIn('Pitch composition error:', res)
            self.assertIn('&lt;err&gt;', res)

    @patch('us_bot_commands.us_pipeline_runner')
    @patch('us_bot_commands.us_digest_builder')
    async def test_usscan_success(self, mock_builder, mock_runner):
        mock_runner.run_us_usd_card_scan = AsyncMock(return_value='data')
        mock_builder.render_us_digest_telegram_html.return_value = '<b>digest</b>'
        res = await us_bot_commands.handle_usscan_command('1', limit=5)
        self.assertEqual(res, '<b>digest</b>')
        mock_runner.run_us_usd_card_scan.assert_awaited_once_with(limit=5)

    @patch('us_bot_commands.us_pipeline_runner', None)
    async def test_usscan_not_configured(self):
        res = await us_bot_commands.handle_usscan_command('')
        self.assertEqual(res, 'Error: Pipeline module not configured.')

    @patch('us_bot_commands.us_pipeline_runner')
    @patch('us_bot_commands.us_digest_builder')
    async def test_usscan_error_escaped(self, mock_builder, mock_runner):
        mock_runner.run_us_usd_card_scan = AsyncMock(side_effect=Exception('<fail>'))
        res = await us_bot_commands.handle_usscan_command('1')
        self.assertIn('Scan error:', res)
        self.assertIn('&lt;fail&gt;', res)

    @patch('us_bot_commands.us_pipeline_runner')
    async def test_swarmscan_empty(self, mock_runner):
        report = SimpleNamespace(matched=[], sources_scanned=4, total_fetched=42)
        mock_runner.run_us_usd_card_scan = AsyncMock(return_value=report)
        res = await us_bot_commands.handle_swarmscan_command('')
        self.assertIn('не найдено', res)
        self.assertIn('4', res)
        self.assertIn('42', res)

    @patch('us_bot_commands.us_pipeline_runner')
    async def test_swarmscan_with_matches_and_limit_clamp(self, mock_runner):
        match = SimpleNamespace(
            swarm_fit=SimpleNamespace(badge='⚡ <TOP>'),
            item=SimpleNamespace(title='Build <AI> Bot', url='https://example.com/job'),
            lead=SimpleNamespace(source_key='hn', budget='$1500', relevance_score=95),
            blueprint=SimpleNamespace(
                total_agents=20,
                estimated_delivery_hours=12,
                recommended_quote_usd=1500.0,
                recommended_rail='Wise',
                net_usd_on_card=1470.0,
                net_kzt_on_card=742350.0,
            ),
        )
        report = SimpleNamespace(matched=[match], sources_scanned=3, total_fetched=15)
        mock_runner.run_us_usd_card_scan = AsyncMock(return_value=report)
        res = await us_bot_commands.handle_swarmscan_command('99')
        mock_runner.run_us_usd_card_scan.assert_awaited_once_with(
            limit=20,
            direct_swarm_mode=True,
            gigs_only=True,
            no_exchanges=True,
            no_paypal_only=True,
            swarm_niche_only=True,
        )
        self.assertIn('[95] Build &lt;AI&gt; Bot', res)
        self.assertIn('⚡ &lt;TOP&gt;', res)
        self.assertIn('20 агентов (~12ч)', res)
        self.assertIn('Wise', res)
        self.assertIn('https://example.com/job', res)

    @patch('us_bot_commands.us_pipeline_runner', None)
    async def test_swarmscan_not_configured(self):
        res = await us_bot_commands.handle_swarmscan_command('')
        self.assertEqual(res, 'Error: Pipeline module not configured.')

    @patch('us_bot_commands.us_pipeline_runner')
    async def test_swarmscan_error_escaped(self, mock_runner):
        mock_runner.run_us_usd_card_scan = AsyncMock(side_effect=Exception('<err>'))
        res = await us_bot_commands.handle_swarmscan_command('')
        self.assertIn('Swarm scan error:', res)
        self.assertIn('&lt;err&gt;', res)

    def test_blueprint_dict_input_escaped(self):
        with patch('ai_swarm_execution_blueprint.build_ai_swarm_blueprint', return_value={'bp': 1}) as mock_build:
            with patch('ai_swarm_execution_blueprint.format_blueprint_markdown', return_value='<b>md</b>'):
                res = us_bot_commands.handle_blueprint_command(
                    {'title': 'x', 'description': 'd', 'budget_usd': 900, 'author': 'Joe', 'url': 'https://x.test'},
                    usd_kzt_rate=510.0,
                )
                self.assertEqual(res, '&lt;b&gt;md&lt;/b&gt;')
                mock_build.assert_called_once_with(
                    title='x',
                    text='d',
                    budget_usd=900,
                    client_name='Joe',
                    source_url='https://x.test',
                    usd_kzt_rate=510.0,
                )

    def test_blueprint_object_input(self):
        class FakeLead:
            def __init__(self):
                self.title = 'Lead Title'

        with patch('ai_swarm_execution_blueprint.build_ai_swarm_blueprint', return_value={}):
            with patch('ai_swarm_execution_blueprint.format_blueprint_markdown', return_value='ok_md'):
                self.assertEqual(us_bot_commands.handle_blueprint_command(FakeLead()), 'ok_md')

    def test_blueprint_none_input_graceful(self):
        with patch('ai_swarm_execution_blueprint.build_ai_swarm_blueprint', return_value={}) as mock_build:
            with patch('ai_swarm_execution_blueprint.format_blueprint_markdown', return_value='fallback_md'):
                res = us_bot_commands.handle_blueprint_command(None)
                self.assertEqual(res, 'fallback_md')
                mock_build.assert_called_once_with(
                    title='Direct client project',
                    text='',
                    budget_usd=None,
                    client_name='',
                    source_url='',
                    usd_kzt_rate=505.0,
                )

    def test_blueprint_error_escaped(self):
        with patch('ai_swarm_execution_blueprint.build_ai_swarm_blueprint', side_effect=RuntimeError('<boom>')):
            res = us_bot_commands.handle_blueprint_command({'title': 'x'})
            self.assertIn('Blueprint error:', res)
            self.assertIn('&lt;boom&gt;', res)


if __name__ == '__main__':
    unittest.main()
