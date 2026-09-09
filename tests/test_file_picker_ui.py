"""Cancellation and stale-response regressions for the actual file-browser code."""
import shutil
import subprocess
import unittest
from pathlib import Path


@unittest.skipUnless(shutil.which("node"), "Node unavailable")
class FilePickerUiTests(unittest.TestCase):
    def test_cancel_reopen_failure_timeout_and_late_response(self):
        script = r"""
const vm=require('vm'),fs=require('fs'),assert=require('assert');
const element=()=>({value:'',textContent:'',children:[],attributes:{},disabled:false,
 classList:{add(){},remove(){}},append(...items){this.children.push(...items)},
 replaceChildren(...items){this.children=items},setAttribute(k,v){this.attributes[k]=v},
 dataset:{},addEventListener(k,v){this[k]=v}});
const nodes=new Map(),timers=new Map();let tid=0;
const dialog={...element(),open:false,querySelector(k){if(!nodes.has(k))nodes.set(k,element());return nodes.get(k)},
 showModal(){this.open=true},close(){this.open=false}};
const box={document:{createElement:element},AbortController,
 setTimeout(fn){const id=++tid;timers.set(id,fn);return id},clearTimeout(id){timers.delete(id)}};
vm.createContext(box);
vm.runInContext(fs.readFileSync(process.argv[1],'utf8')+';this.Picker=LocalFileBrowser',box);
const requests=[],chosen=[];
const browse=(path,signal)=>new Promise((resolve,reject)=>requests.push({path,signal,resolve,reject}));
const picker=new box.Picker(dialog,browse,(role,path)=>chosen.push({role,path}));
const response=path=>({path,parent:null,roots:[],entries:[{name:'match.mkv',path:path+'/match.mkv',kind:'video',size_bytes:5}],truncated:false});
const flush=()=>new Promise(resolve=>setImmediate(resolve));
(async()=>{
 picker.open('pov');const old=requests[0];
 picker.close();assert(!dialog.open);assert(old.signal.aborted);
 picker.open('replay');const fresh=requests[1];
 old.resolve(response('C:/old'));await flush();assert.equal(picker.current,null);
 fresh.resolve(response('D:/new'));await flush();assert.equal(picker.current.path,'D:/new');
 nodes.get('#picker-list').children[0].onclick();
 assert(!nodes.get('[data-picker-select]').disabled);
 nodes.get('[data-picker-select]').onclick();
 assert.deepEqual(chosen,[{role:'replay',path:'D:/new/match.mkv'}]);assert(!dialog.open);
 picker.open('pov');requests[2].reject(new Error('permission denied'));await flush();
 assert(dialog.open);assert(nodes.get('#picker-status').textContent.includes('permission denied'));
 assert(nodes.get('[data-picker-select]').disabled);
 picker.load('C:/retry');requests[3].resolve(response('C:/retry'));await flush();
 assert.equal(picker.current.path,'C:/retry');
 picker.load('C:/slow');const slow=requests[4];
 slow.signal.addEventListener('abort',()=>slow.reject(new Error('aborted')));
 [...timers.values()][0]();await flush();
 assert(nodes.get('#picker-status').textContent.includes('超时'));
 nodes.get('[data-picker-cancel]').onclick();assert(!dialog.open);
 picker.open('pov');requests[5].resolve(response('C:/last'));await flush();
 assert.equal(picker.current.path,'C:/last');assert(dialog.open);picker.close();
})().catch(error=>{console.error(error);process.exitCode=1});
"""
        source = Path(__file__).resolve().parents[1] / "valorant_prep/web/file-picker.js"
        subprocess.run(["node", "-e", script, str(source)], check=True, capture_output=True)


if __name__ == "__main__":
    unittest.main()
