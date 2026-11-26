'use strict'
const { spawnSync } = require('node:child_process')
const path = require('node:path')
const { mkdirSync } = require('node:fs')
const { pythonCommand } = require('../electron/bridge.cjs')
const root = path.resolve(__dirname, '..')
const temporary = path.join(root, 'build', 'test-temp')
mkdirSync(temporary, { recursive: true })
const environment = { ...process.env, PYTHONPATH: path.join(root, 'src'), PYTHONUTF8: '1', TEMP: temporary, TMP: temporary }
for (const suite of ['test_core', 'test_service', 'test_filename_parser', 'test_import', 'test_metadata_rules', 'test_metadata_v12', 'test_metadata_v13', 'test_komga', 'test_komga_manifest', 'test_komga_sync', 'test_komga_remote', 'test_komga_media', 'test_komga_v12', 'test_komga_v13', 'test_batch_review', 'test_komga_auto', 'test_komga_jobs', 'test_auto_service', 'test_variant_folders', 'test_variant_reimport', 'test_variant_import', 'test_variant_repair_v2', 'test_variant_upgrade_regression', 'test_scrape', 'test_scrape_galleries', 'test_scrape_storefronts', 'test_scrape_bookwalker', 'test_scrape_catalogs', 'test_model_transport', 'test_model_runtime', 'test_model_assist', 'test_komga_compare', 'test_upload_review', 'test_chatgpt_plan', 'test_library_agent', 'test_library_search', 'test_search_galleries', 'test_search_stores']) {
  const result = spawnSync(pythonCommand(root), ['-m', 'unittest', `tests.${suite}`, '-v'], { cwd: root, env: environment, stdio: 'inherit' })
  if (result.status !== 0) process.exit(result.status || 1)
}
