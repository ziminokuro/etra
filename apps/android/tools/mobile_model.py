"""Specialize the verified Marian export for incremental on-device decoding."""
import struct
from pathlib import Path
root=Path(__file__).resolve().parents[1]
build=root/'build'
out=root/'assets'
import onnx
from onnx import helper as h, TensorProto as T

enc=onnx.load(build/'enc.onnx')
dec=onnx.load(build/'dec.onnx')
g=dec.graph
shared='model.shared.weight_merged_0'
src=next(t for t in enc.graph.initializer if t.name=='embed_tokens.weight_quantized')
table=next(t for t in g.initializer if t.name==shared+'_quantized')
assert src.raw_data==table.raw_data and list(src.dims)==[65001,512]
enc.graph.input.append(h.make_tensor_value_info(src.name,T.UINT8,list(src.dims)))
enc.graph.initializer.remove(src)
g.initializer.remove(next(t for t in g.initializer if t.name==shared))
# Both ONNX branches return their last hidden state. Keep the output projection
# outside the If so the runtime can prepack its weight once per session.
branch=g.node[0]
assert branch.op_type=='If' and branch.output[0]=='logits'
for attr in branch.attribute:
    sub=attr.g
    head=next(n for n in sub.node if n.output[0]=='/lm_head/MatMul_output_0')
    sub.output[0].CopyFrom(h.make_tensor_value_info(head.input[0],T.FLOAT,['batch_size','decoder_sequence_length',512]))
    for n in list(sub.node):
        if n.output[0] in ('model.shared.weight_transposed','model.shared.weight_transposed_quantized','/lm_head/MatMul_output_0','logits'):
            sub.node.remove(n)
branch.output[0]='final_states'
g.node.extend([
    h.make_node('Transpose',[shared+'_quantized'],['Wt'],perm=[1,0]),
    h.make_node('DynamicQuantizeLinear',['final_states'],['q','scale','zero']),
    h.make_node('MatMulInteger',['q','Wt','zero',shared+'_zero_point'],['int_logits']),
    h.make_node('Cast',['int_logits'],['projection'],to=T.FLOAT),
    h.make_node('Mul',['scale',shared+'_scale'],['combined_scale']),
    h.make_node('Mul',['projection','combined_scale'],['lm_logits']),
    h.make_node('Add',['lm_logits','final_logits_bias_merged_0'],['logits'])
])
for name,m in [('encoder',enc),('decoder',dec)]:
    onnx.checker.check_model(m)
    b=m.SerializeToString()
    (out/(name+'.onnx')).write_bytes(b)
    print(name,len(b))
# The APK maps the very same quantized rows for the encoder. No second embedding payload.
offset=b.index(table.raw_data[:2048])
assert b[offset:offset+len(table.raw_data)]==table.raw_data
(out/'offset.dat').write_bytes(struct.pack('>I',offset))
print('embedding',offset)
