"""In a Quant Desk checkout with its Python dependencies and the candidate importer."""
import importlib.util
from pathlib import Path
import json
from test_protocol import filled, lab
from collect import transfer

def test_private_learning_import(lab,tmp_path):
    spec=importlib.util.spec_from_file_location("execution_lab.pad_learning",Path(__file__).resolve().parents[1]/"execution_lab"/"executor_learning.py")
    m=importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    lab.web({"stage":"idle"})
    lab.pad("next",{})
    lab.pad('finish',filled(lab))
    assert transfer(tmp_path,tmp_path/'out')==1
    export=tmp_path/'out'/'learning-C-demo.json'
    dest=tmp_path/'test-journal.sqlite3'
    a=m.learn(export,dest)
    assert a['inserted']==1 and a['reports'][0]['platform']=='local'
    assert m.learn(export,dest)['inserted']==0
