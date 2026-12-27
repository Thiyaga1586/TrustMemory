import {test} from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {isTransferTrace,isProbe} from '../../src/features/transfer/types.ts';
test('recorded decisions satisfy the transfer trace boundary',()=>{
 const data=JSON.parse(readFileSync(new URL('../../public/research/recorded-transfer.json',import.meta.url),'utf8'));
 assert.ok(data.decisions.length>=3);
 assert.ok(data.decisions.every(isTransferTrace));
 assert.equal(isTransferTrace({...data.decisions[0],matched_preconditions:'invalid'}),false);
 assert.equal(isTransferTrace({...data.decisions[0],final_decision:'ACCEPT_ALL'}),false);
 assert.equal(isTransferTrace(null),false);
});

test('probe replay rejects malformed measurements and rationale',()=>{
 const data=JSON.parse(readFileSync(new URL('../../public/research/recorded-transfer.json',import.meta.url),'utf8'));
 const probe=Object.values(data.probes)[0];assert.ok(isProbe(probe));
 assert.equal(isProbe({...probe,rationale:{invalid:true}}),false);
 assert.equal(isProbe({...probe,write_overhead_ratio:Infinity}),false);
});
