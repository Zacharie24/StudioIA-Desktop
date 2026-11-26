import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from modules.youtube_analyzer import project_library as lib

class LibraryTests(unittest.TestCase):
    def test_classify_and_undo_preserves_original(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d)/'projects';root.mkdir();source=root/'source.mp4';source.write_bytes(b'original')
            dest=root/'Channel'/'Sur YouTube'/'Title'
            with patch.object(lib.paths,'PROJECTS_DIR',root),patch.object(lib,'registry',return_value=Path(d)/'registry.json'):
                row={'key':'1','source':str(source),'destination':str(dest),'existing':'','title':'Titre','thumbnail':''}
                lib.apply({'items':[row]})
                self.assertTrue((dest/'Titre.mp4').samefile(source))
                lib.undo()
                self.assertEqual(source.read_bytes(),b'original')
                self.assertFalse(dest.exists())

    def test_outside_destination_refused(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d)/'projects';root.mkdir();source=root/'source.mp4';source.touch()
            with patch.object(lib.paths,'PROJECTS_DIR',root),patch.object(lib,'registry',return_value=Path(d)/'registry.json'):
                with self.assertRaises(ValueError):
                    lib.apply({'items':[{'source':str(source),'destination':str(Path(d)/'outside')}]})

    def test_windows_names(self):
        self.assertEqual(lib.safe_name('CON'),'_CON')
        self.assertNotIn(':',lib.safe_name('Prière : paix / nuit?'))

if __name__=='__main__':unittest.main()
