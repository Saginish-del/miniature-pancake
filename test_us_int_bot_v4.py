import unittest
import tempfile
import os
import asyncio
from unittest.mock import MagicMock, patch, AsyncMock

import us_bot_commands
from us_payout_tracker import USPayoutStore

class TestUSBotCommands(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.db_fd, self.db_path = tempfile.mkstemp(suffix='.db')
        self.store = USPayoutStore(self.db_path)

    def tearDown(self):
        self.store.close()
        if os.path.exists(self.db_path):
            os.remove(self.db_path)

    # US Mode Tests
    def test_usmode_on(self):
        state, msg = us_bot_commands.handle_usmode_command('on', current_enabled=False)
        self.assertTrue(state)
        self.assertIn('ENABLED', msg)

    def test_usmode_off(self):
        state, msg = us_bot_commands.handle_usmode_command('off', current_enabled=True)
        self.assertFalse(state)
        self.assertIn('DISABLED', msg)

    # US Calc Tests
    @patch('us_bot_commands.calc.compare_usd_card_payouts')
    @patch('us_bot_commands.calc.format_payout_summary_html')
    def test_uscalc_valid(self, mock_fmt, mock_calc):
        mock_fmt.return_value = 'calc_html'
        res = us_bot_commands.handle_uscalc_command('1000')
        self.assertEqual(res, 'calc_html')
        mock_calc.assert_called_with(1000.0, target_currency='USD_CARD', usd_kzt_rate=505.0)

    def test_uscalc_invalid(self):
        res = us_bot_commands.handle_uscalc_command('bad')
        self.assertEqual(res, 'Invalid amount.')

    # Payout Tracker Tests
    def test_uspayouts_add_success(self):
        res = us_bot_commands.handle_uspayouts_command('add ClientA | ProjectB | 500 | swift', store=self.store)
        self.assertIn('✅ Deal added', res)
        deals = self.store.list_deals()
        self.assertEqual(len(deals), 1)
        self.assertEqual(deals[0].client_name, 'ClientA')

    def test_uspayouts_add_invalid(self):
        res = us_bot_commands.handle_uspayouts_command('add ClientA', store=self.store)
        self.assertIn('Usage:', res)

    def test_uspayouts_stage_update(self):
        deal = self.store.create_deal(client_name='X', project_title='Y', gross_usd=100)
        res = us_bot_commands.handle_uspayouts_command(f'stage {deal.id} call_booked', store=self.store)
        self.assertIn('updated to stage <b>call_booked</b>', res)
        updated = self.store.get_deal(deal.id)
        self.assertEqual(updated.stage, 'call_booked')

    def test_uspayouts_summary(self):
        self.store.create_deal(client_name='X', project_title='Y', gross_usd=100)
        res = us_bot_commands.handle_uspayouts_command('', store=self.store)
        self.assertIn('US Freelance Payout Tracker Summary', res)
        self.assertIn('Total Deals:', res)

    # Pitch Tests
    @patch('us_bot_commands.compose_us_outreach')
    @patch('us_bot_commands.format_us_outreach_html')
    def test_uspitch_valid(self, mock_fmt, mock_comp):
        mock_fmt.return_value = 'pitch_html'
        data = {'title': 'T', 'company': 'C'}
        res = us_bot_commands.handle_uspitch_command(data)
        self.assertEqual(res, 'pitch_html')

    def test_uspitch_error(self):
        res = us_bot_commands.handle_uspitch_command(None)
        self.assertIn('Pitch composition error', res)

    # Scan Tests (Async)
    async def test_usscan_success(self):
        with patch('us_bot_commands.us_pipeline_runner') as mock_run:
            with patch('us_bot_commands.us_digest_builder') as mock_build:
                mock_run.run_us_usd_card_scan = AsyncMock(return_value={'data': 1})
                mock_build.render_us_digest_telegram_html.return_value = 'digest'
                res = await us_bot_commands.handle_usscan_command('args')
                self.assertEqual(res, 'digest')

    async def test_usscan_no_module(self):
        with patch('us_bot_commands.us_pipeline_runner', None):
            res = await us_bot_commands.handle_usscan_command('args')
            self.assertIn('not configured', res)

    # Integration / Flow Verification
    def test_payout_tracker_lifecycle(self):
        deal = self.store.create_deal(client_name='A', project_title='B', gross_usd=100)
        self.assertEqual(deal.stage, 'pitched')
        self.store.update_stage(deal.id, 'paid_to_card')
        deal2 = self.store.get_deal(deal.id)
        self.assertEqual(deal2.stage, 'paid_to_card')
        self.assertTrue(len(deal2.paid_at) > 0)

    def test_stage_validation(self):
        with self.assertRaises(ValueError):
            self.store.update_stage(1, 'non_existent_stage')

    def test_rail_normalization(self):
        deal = self.store.create_deal(client_name='A', project_title='B', gross_usd=100, payout_rail='SWIFT')
        self.assertEqual(deal.payout_rail, 'swift_wire')

    def test_bot_command_existence(self):
        self.assertTrue(callable(us_bot_commands.handle_usmode_command))
        self.assertTrue(callable(us_bot_commands.handle_uscalc_command))
        self.assertTrue(callable(us_bot_commands.handle_uspayouts_command))
        self.assertTrue(callable(us_bot_commands.handle_uspitch_command))
        self.assertTrue(asyncio.iscoroutinefunction(us_bot_commands.handle_usscan_command))

    def test_summary_calculation(self):
        self.store.create_deal(client_name='C1', project_title='P1', gross_usd=200)
        self.store.create_deal(client_name='C2', project_title='P2', gross_usd=300)
        summary = self.store.summarize()
        self.assertEqual(summary.total_deals, 2)
        self.assertEqual(summary.active_pipeline_usd, 500.0)

    def test_delete_deal(self):
        deal = self.store.create_deal(client_name='C1', project_title='P1', gross_usd=200)
        self.assertTrue(self.store.delete_deal(deal.id))
        self.assertIsNone(self.store.get_deal(deal.id))