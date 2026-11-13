#!/usr/bin/env python3
"""Run the actual embedded worklet in Node with a mock AudioWorklet host."""
import json, pathlib, subprocess, tempfile
root=pathlib.Path(__file__).resolve().parents[1]
source=(root/'shim/emscripten/webaudio.c').read_text()
block=source.split('var SRC = [',1)[1].split('].join',1)[0]
lines=[json.loads(line.strip().rstrip(',')) for line in block.splitlines() if line.strip().startswith('"')]
test=r'''
const assert=require('assert');
let Worklet;
global.AudioWorkletProcessor=class {constructor(){this.messages=[];this.port={postMessage:x=>this.messages.push(x)};}};
global.registerProcessor=(_name,ctor)=>Worklet=ctor;
SOURCE
function make(bps,position=0) {
 const sab=new SharedArrayBuffer(65544),u8=new Uint8Array(sab),i32=new Int32Array(sab);
 Atomics.store(i32,16385,position);
 const p=new Worklet({processorOptions:{sab,writeOff:65536,readOff:65540,ringOff:0,size:65536,bytesPer:bps,generation:1}});
 return {p,u8,i32};
}
let {p,u8,i32}=make(2,65534);
u8[65534]=0;u8[65535]=128;u8[0]=255;u8[1]=127;
Atomics.store(i32,16384,65538);
let out=new Float32Array(3);p.process([],[[out]]);
assert.deepStrictEqual(Array.from(out),[-1,32767/32768,0]);
assert.deepStrictEqual(p.messages,[{position:65538,generation:1}]);
p.port.onmessage({data:{position:0xffffffff,generation:2}});
u8[65535]=0;u8[0]=0;Atomics.store(i32,16384,1);
p.process([],[[new Float32Array(1)]]);
assert.deepStrictEqual(p.messages[1],{position:1,generation:2});
({p,u8,i32}=make(1));u8.set([0,128,255]);Atomics.store(i32,16384,3);
out=new Float32Array(4);p.process([],[[out]]);
assert.deepStrictEqual(Array.from(out),[-1,0,127/128,0]);
assert.deepStrictEqual(p.messages,[{position:3,generation:1}]);
console.log('actual worklet: unsigned8/signed16 PCM, byte cursors, ring wrap, reset tokens, underrun PASS');
'''.replace('SOURCE','\n'.join(lines))
with tempfile.TemporaryDirectory(prefix='emu-audio-worklet-') as d:
 p=pathlib.Path(d)/'test.js';p.write_text(test)
 subprocess.run(['node',str(p)],check=True)
