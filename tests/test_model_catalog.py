import io
import json
from pathlib import Path
import struct
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

from backend import gguf, image_settings, model_catalog, settings
import server


class ModelCatalogTests(unittest.TestCase):
    def setUp(self):
        self.root=Path(self.enterContext(TemporaryDirectory()))
        self.library=self.root/'Models'
        self.library.mkdir()

    def file(self,name,in_library=True,metadata=None):
        path=(self.library if in_library else self.root)/name
        path.parent.mkdir(parents=True,exist_ok=True)
        if metadata is None:metadata={'general.architecture':'llama','tokenizer.ggml.model':'llama'}
        def string(value):
            encoded=value.encode()
            return struct.pack('<Q',len(encoded))+encoded
        entries=[]
        for key,value in metadata.items():
            data=struct.pack('<I',8)+string(value) if isinstance(value,str) else struct.pack('<II',4,value)
            entries.append(string(key)+data)
        path.write_bytes(struct.pack('<4sIQQ',b'GGUF',3,0,len(entries))+b''.join(entries))
        return str(path)

    def test_library_lists_complete_models_and_pairs_a_projector(self):
        self.file('normal.gguf')
        self.file('Vision/vision-00001-of-00002.gguf')
        self.file('Vision/vision-00002-of-00002.gguf')
        projector=self.file('Vision/mmproj-f16.gguf')
        self.file('Missing/missing-00001-of-00002.gguf')
        self.file('Vision/dspark-f16.gguf')
        models={model.id:model for model in model_catalog.scan(self.library)}
        self.assertEqual(set(models),{'normal.gguf','Vision/vision-00001-of-00002.gguf'})
        self.assertEqual(str(models['Vision/vision-00001-of-00002.gguf'].projector),projector)
        with self.assertRaises(ValueError):model_catalog.select(self.library,'../normal.gguf')

    def test_library_uses_only_root_and_direct_subfolders(self):
        self.file('root.gguf')
        self.file('Text/direct.gguf')
        self.file('IMG/Z-Image/text-encoder.gguf')
        self.assertEqual([model.id for model in model_catalog.scan(self.library)],['Text/direct.gguf','root.gguf'])
        self.assertFalse(model_catalog.available(self.library,'IMG/Z-Image/text-encoder.gguf'))
        with self.assertRaises(ValueError):model_catalog.select(self.library,'IMG/Z-Image/text-encoder.gguf')

    def test_old_nested_catalog_selection_falls_back_to_its_saved_profile(self):
        model=self.file('manual.gguf',False)
        catalog_model='IMG/Flux/encoder.gguf'
        self.file(catalog_model)
        config=settings.validate({'model':model,'models_directory':str(self.library),'catalog_model':catalog_model})
        self.assertEqual(config['catalog_model'],'')
        self.assertEqual(settings.with_catalog_model(config)['model'],model)

    def test_metadata_reader_finds_keys_after_vocabulary_spanning_multiple_blocks(self):
        def string(value):
            return struct.pack('<Q',len(value))+value

        path=self.library/'vocabulary.gguf'
        vocabulary=string(b'tokenizer.ggml.tokens')+struct.pack('<IIQ',9,8,10_000)+string(b'word')*10_000
        architecture=string(b'general.architecture')+struct.pack('<I',8)+string(b'llama')
        tokenizer=string(b'tokenizer.ggml.model')+struct.pack('<I',8)+string(b'llama')
        path.write_bytes(struct.pack('<4sIQQ',b'GGUF',3,0,3)+architecture+vocabulary+tokenizer)
        self.assertEqual(gguf.read_metadata(gguf.file_identity(path),lambda key:key.endswith('.model')),
                         {'tokenizer.ggml.model':'llama'})

    def test_lists_language_models_instead_of_diffusion_models_and_image_assets(self):
        self.file('Chat/Vision Chat.gguf',metadata={'general.architecture':'qwen3vl','tokenizer.ggml.model':'gpt2'})
        self.file('Chat/mmproj.gguf',metadata={'general.architecture':'clip','general.type':'mmproj'})
        self.file('Image/Misleading Name.gguf',metadata={'general.architecture':'flux','tokenizer.ggml.model':'gpt2'})
        self.file('Image/Z image.gguf',metadata={'general.name':'Z Image'})
        self.file('Embeddings/Text embeddings.gguf',metadata={
            'general.architecture':'llama','llama.pooling_type':1,'tokenizer.ggml.model':'llama'})
        encoder=self.file('Image/Configured encoder.gguf',metadata={'general.architecture':'qwen3','tokenizer.ggml.model':'gpt2'})
        image_config=self.root/'image-settings.json'
        image_config.write_text(json.dumps({'encoder':encoder}))
        with patch.object(image_settings,'FILE',image_config):
            models=model_catalog.scan(self.library)
            self.assertEqual([model.id for model in models],['Chat/Vision Chat.gguf'])
            self.assertEqual(models[0].projector.name,'mmproj.gguf')
            self.assertFalse(model_catalog.available(self.library,'Image/Misleading Name.gguf'))
            self.assertFalse(model_catalog.available(self.library,'Image/Configured encoder.gguf'))
            with self.assertRaises(ValueError):model_catalog.select(self.library,'Image/Misleading Name.gguf')

    def test_setting_folder_preserves_existing_model_paths(self):
        model=self.file('manual.gguf',False)
        previous=settings.validate({'model':model})
        updates={'models_directory':str(self.library)}
        normal=settings.profile_candidate(previous,updates)
        advanced=settings.profile_candidate(previous,{**updates,'advanced':{
            'enabled':True,'overrides':{'--model':[['--model',model]]}}})
        self.assertEqual(normal['model'],model)
        self.assertEqual(normal['catalog_model'],'')
        self.assertEqual(advanced['models_directory'],str(self.library))
        self.assertEqual(settings.advanced_overrides(advanced)['--model'],[['--model',model]])

    def test_catalog_selection_uses_profile_settings_without_replacing_sources(self):
        picked=self.file('Vision/local.gguf')
        projector=self.file('Vision/mmproj.gguf')
        original=self.file('manual.gguf',False)
        profile={'--model':[['--model',original]],'--models-dir':[['--models-dir','/other']],
                 '--temp':[['--temp','0.4']]}
        saved=settings.validate({'model':original,'models_directory':str(self.library),'catalog_model':'Vision/local.gguf',
                                 'advanced':{'enabled':True,'overrides':profile}})
        live=settings.with_catalog_model(saved)
        self.assertEqual(live['advanced']['overrides'],{'--model':[['--model',picked]],
                         '--mmproj':[['--mmproj',projector]],'--temp':[['--temp','0.4']]})
        self.assertEqual(saved['advanced']['overrides'],profile)
        self.assertEqual(settings.with_catalog_model({**saved,'catalog_model':''})['advanced']['overrides'],profile)
        normal=settings.with_catalog_model({**saved,'advanced':{'enabled':False,'overrides':profile}})
        self.assertEqual((normal['model'],normal['mmproj']),(picked,projector))

    def test_catalog_selection_post_saves_a_global_choice_and_preserves_manual_path(self):
        model=self.file('manual.gguf',False)
        picked=self.file('new.gguf')
        initial=settings.validate({'model':model,'models_directory':str(self.library)})
        child=Mock()
        handler=object.__new__(server.Handler)
        handler.path='/api/models/selection'
        handler.request_allowed=lambda:True
        handler.json_response=Mock()
        body=json.dumps({'model':'new.gguf'}).encode()
        headers=Mock()
        values={'Content-Length':str(len(body)),'Origin':'http://127.0.0.1:8765','Host':'127.0.0.1:8765'}
        headers.get.side_effect=values.get
        headers.get_content_type.return_value='application/json'
        handler.headers=headers
        handler.rfile=io.BytesIO(body)
        with (patch.object(settings,'FILE',self.root/'settings.json'),patch.object(settings,'ROOT',self.root),
              patch.object(server,'config',initial),patch.object(server,'process',child),
              patch.object(server,'sleeping',False),patch.object(server,'loading',False),
              patch.object(server,'active_requests',0),patch.object(server,'last_activity',0),
              patch.object(server,'image_busy',False),patch.object(server.voice_capture,'session',None),
              patch.object(server,'stop_engine') as stop,patch.object(server.engine,'start',return_value=child) as start):
            handler.do_POST()
            self.assertEqual(server.config['model'],model)
            self.assertEqual(settings.load()['catalog_model'],'new.gguf')
            self.assertEqual(settings.with_catalog_model(start.call_args.args[0])['model'],picked)
        stop.assert_called_once_with(child)
        handler.json_response.assert_called_once_with(200,{'folder':True,'selected':'new.gguf','name':'new'})

    def test_folder_only_change_does_not_reload_an_existing_model(self):
        initial=settings.validate({'model':self.file('manual.gguf',False)})
        handler=object.__new__(server.Handler)
        handler.json_response=Mock()
        with (patch.object(settings,'FILE',self.root/'settings.json'),patch.object(settings,'ROOT',self.root),
              patch.object(server,'config',initial),patch.object(server,'sleeping',False),
              patch.object(server,'loading',False),patch.object(server,'active_requests',0),
              patch.object(server,'image_busy',False),patch.object(server.voice_capture,'session',None),
              patch.object(server,'settings_info',return_value={}),patch.object(server.engine,'start') as start,
              patch.object(model_catalog,'preload') as preload):
            handler.change_llama_settings(lambda current: settings.profile_candidate(current,{'models_directory':str(self.library)}),select_model=False)
            self.assertEqual(settings.load()['models_directory'],str(self.library))
            self.assertEqual(settings.load()['model'],initial['model'])
        start.assert_not_called()
        preload.assert_called_once_with(str(self.library))
