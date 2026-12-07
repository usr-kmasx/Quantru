from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest

from backend import llama_options


def help_row(syntax, description):
    if len(syntax) > 37:
        return f'{syntax}\n{" " * 40}{description}\n'
    return f'{syntax:<40}{description}\n'


HELP = (
    '----- common params -----\n\n'
    + help_row('-h,    --help, --usage', 'print usage and exit')
    + help_row('--list-devices', 'print list of available devices and exit')
    + help_row('-m,    --model FNAME', 'model path to load')
    + help_row('-hf,   -hfr, --hf-repo <user>/<model>[:quant]', 'Hugging Face model repository')
    + help_row('-hft,  --hf-token TOKEN', 'access token (default: value from HF_TOKEN environment variable)')
    + help_row('--repack, -nr, --no-repack', 'whether to enable weight repacking (default: enabled)')
    + help_row('--no-host', 'bypass host buffer allowing extra buffers to be used')
    + help_row('-tb,   --threads-batch N', 'threads to use during batch processing (default:')
    + f'{" " * 40}same as --threads)\n'
    + help_row('-ot,   --override-tensor <tensor name pattern>=<buffer type>,...', 'override tensor buffer type')
    + help_row('--control-vector-layer-range START END', 'start and end layer')
    + help_row('--reverse-prompt PROMPT', 'halt generation at PROMPT')
    + help_row('--ple, --shard FNAME,...', 'extra GGUF shards; may be given more than once')
    + '----- sampling params -----\n\n'
    + help_row('--temp, --temperature N', 'temperature (default: 0.80)')
    + help_row('--samplers SAMPLERS', 'samplers (default: penalties;dry;top_k;temperature)')
    + help_row('--keep N', 'number of tokens to keep (default: 0, -1 = all)')
    + help_row('--ctx-size N', 'context size (default: 0 = loaded from model)')
    + help_row('--draft N', 'the argument has been removed. use --spec-draft-n-max')
    + '----- example-specific params -----\n\n'
    + help_row('--path PATH', 'path to serve static files from (default: )')
    + help_row('--cors-methods METHODS', 'allowed methods (default: GET, POST, DELETE, OPTIONS)')
    + help_row('--split-mode {none,layer,row,tensor}', 'how to split the model across multiple GPUs')
    + f'{" " * 40}- layer (default): split layers and KV across GPUs\n'
    + help_row('--mmproj FILE', 'path to a multimodal projector file')
    + help_row('--temp, --temperature N', 'temperature (default: 0.80)')
)


class HelpParserTests(unittest.TestCase):
    def setUp(self):
        self.options = llama_options.parse_help(HELP)
        self.by_key = {option['key']: option for option in self.options}

    def test_builds_canonical_options_and_excludes_commands_and_removed_flags(self):
        self.assertEqual(len(self.options), len(self.by_key))
        self.assertEqual(self.by_key['--temp']['flags'], ['--temp', '--temperature'])
        self.assertEqual(self.by_key['--temp']['group'], 'sampling params')
        self.assertEqual(self.by_key['--repack']['flags'], ['--repack', '-nr', '--no-repack'])
        self.assertEqual(self.by_key['--no-host']['flags'], ['--no-host'])
        self.assertNotIn('--help', self.by_key)
        self.assertNotIn('--list-devices', self.by_key)
        self.assertNotIn('--draft', self.by_key)

    def test_preserves_wrapped_description_and_distinguishes_argument_boundaries(self):
        self.assertEqual(self.by_key['--control-vector-layer-range']['arguments'], ['START', 'END'])
        self.assertEqual(self.by_key['--override-tensor']['arguments'], ['<tensor name pattern>=<buffer type>,...'])
        self.assertEqual(self.by_key['--hf-repo']['flags'], ['-hf', '-hfr', '--hf-repo'])
        self.assertEqual(self.by_key['--hf-repo']['description'], 'Hugging Face model repository')
        self.assertEqual(self.by_key['--threads-batch']['description'], 'threads to use during batch processing (default:\nsame as --threads)')

    def test_extracts_native_defaults_and_control_hints(self):
        self.assertEqual(self.by_key['--temp']['default'], '0.80')
        self.assertEqual(self.by_key['--threads-batch']['default'], 'same as --threads')
        self.assertEqual(self.by_key['--split-mode']['default'], 'layer')
        self.assertEqual(self.by_key['--keep']['default'], '0')
        self.assertEqual(self.by_key['--ctx-size']['default'], '0')
        self.assertEqual(self.by_key['--cors-methods']['default'], 'GET, POST, DELETE, OPTIONS')
        self.assertEqual(self.by_key['--samplers']['default'], 'penalties;dry;top_k;temperature')
        self.assertEqual(self.by_key['--path']['default'], '')
        self.assertIsNone(self.by_key['--model']['default'])
        self.assertEqual(self.by_key['--model']['picker'], 'gguf')
        self.assertEqual(self.by_key['--mmproj']['picker'], 'gguf')
        self.assertEqual(self.by_key['--path']['picker'], 'directory')
        self.assertTrue(self.by_key['--hf-token']['secret'])
        self.assertTrue(self.by_key['--shard']['repeatable'])


class OverrideTests(unittest.TestCase):
    def setUp(self):
        self.options = llama_options.parse_help(HELP)

    def test_validates_and_clones_exact_argv(self):
        overrides = {
            '--repack': [['--repack'], ['-nr']],
            '--model': [['-m', '/tmp/a model.gguf']],
            '--control-vector-layer-range': [['--control-vector-layer-range', '-1', '3']],
            '--reverse-prompt': [['--reverse-prompt', '--help']],
            '--shard': [['--ple', 'first.gguf'], ['--shard', 'second.gguf']],
        }
        validated = llama_options.validate_overrides(overrides, self.options)
        self.assertEqual(validated, overrides)
        overrides['--model'][0][1] = 'other.gguf'
        self.assertEqual(llama_options.arguments(validated), [
            '--repack', '-nr', '-m', '/tmp/a model.gguf', '--control-vector-layer-range', '-1', '3',
            '--reverse-prompt', '--help', '--ple', 'first.gguf', '--shard', 'second.gguf',
        ])
        self.assertEqual(llama_options.arguments({}), [])
        self.assertEqual(llama_options.value(validated, '--model'), '/tmp/a model.gguf')
        self.assertEqual(llama_options.value(validated, '--shard'), 'second.gguf')
        self.assertIs(llama_options.value(validated, '--repack'), False)
        self.assertIs(llama_options.value({'--no-host': [['--no-host']]}, '--no-host'), True)
        self.assertIs(llama_options.value({'--repack': [['--repack']]}, '--repack'), True)
        self.assertEqual(llama_options.value(validated, '--temp', 42), 42)

    def test_rejects_unknown_flags_wrong_arity_and_invalid_arguments(self):
        for overrides in (
            {'--help': [['--help']]},
            {'--model': [['--help', 'foo']]},
            {'--model': [['-m']]},
            {'--model': [['-m', 'file.gguf', '--help']]},
            {'--model': [['-m', 'file.gguf\0']]},
            {'--model': [['-m', 'file\ud800.gguf']]},
            {'--model': [['-m', 42]]},
            {'--model': ['-m', 'file.gguf']},
            {'--model': [[]]},
            {'-m': [['-m', 'file.gguf']]},
            [],
        ):
            with self.subTest(overrides=overrides), self.assertRaises(ValueError):
                llama_options.validate_overrides(overrides, self.options)


class CatalogTests(unittest.TestCase):
    def test_uses_binary_library_path_and_refreshes_after_atomic_replacement(self):
        with TemporaryDirectory() as directory:
            version = Path(directory) / 'b13046'
            version.mkdir()
            binary = version / 'llama-server'
            counter = version / 'count'

            def put_binary(flag):
                staged = version / 'replacement'
                staged.write_text(
                    f'#!{sys.executable}\n'
                    'import os, sys\n'
                    'from pathlib import Path\n'
                    'assert sys.argv[1:] == ["--help"]\n'
                    'base = Path(__file__).parent\n'
                    'assert os.environ["LD_LIBRARY_PATH"].split(os.pathsep)[0] == str(base)\n'
                    'with (base / "count").open("a") as marker: marker.write("1")\n'
                    f'print({("----- common params -----\n" + help_row(flag, "test option"))!r})\n'
                )
                staged.chmod(0o700)
                staged.replace(binary)

            self.assertEqual(llama_options.catalog(None), [])
            self.assertEqual(llama_options.catalog(version), [])
            put_binary('--first')
            self.assertEqual(llama_options.catalog(version)[0]['key'], '--first')
            self.assertEqual(llama_options.catalog(version)[0]['key'], '--first')
            self.assertEqual(counter.read_text(), '1')
            put_binary('--other')
            self.assertEqual(llama_options.catalog(version)[0]['key'], '--other')
            self.assertEqual(counter.read_text(), '11')

    def test_reports_a_failed_help_command(self):
        with TemporaryDirectory() as directory:
            version = Path(directory)
            binary = version / 'llama-server'
            binary.write_text('#!/bin/sh\nexit 1\n')
            binary.chmod(0o700)
            with self.assertRaisesRegex(RuntimeError, 'llama-server --help'):
                llama_options.catalog(version)
