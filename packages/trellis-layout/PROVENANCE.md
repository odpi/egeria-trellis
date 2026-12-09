# Provenance of `trellis_layout/`

Every file under `trellis_layout/` except `__init__.py` is a copy of a file under `layout-profiles/` in
[odpi/egeria-workspaces](https://github.com/odpi/egeria-workspaces), at the same relative path.

- **Upstream repository:** https://github.com/odpi/egeria-workspaces
- **Upstream path:** `layout-profiles/`
- **Commit:** `28abd3b8aa4126a9867fb898688b09ea47b4fabb` ("Merge pull request #950", committed 2026-11-30T20:03:22Z)
- **Files:** 85, all regular files (mode 100644). `trellis_layout/__init__.py` is new in trellis and is not listed.
- **History:** not imported. The upstream history stays upstream, referenced by the commit above.

## Licences

- The copied files are licensed under the Apache License, Version 2.0, as the upstream repository is (its `LICENSE`).
  trellis is also Apache-2.0. The upstream files carry no per-file headers; none were added.
- `samples/ds000117/` (a names-and-sizes list and `dataset_description.json`) comes from the BIDS example dataset
  ds000117 (bids-standard/bids-examples @ 5e00d47b), licensed CC0 as its `dataset_description.json` states.
- `SOURCES.md` (modified in trellis: the D-LP-3 entry is appended) records the origin of every profile, sample and test input, and the third-party
  specifications and tools that are restated as facts or named only (BIDS specification, CC-BY-4.0; CalculiX and Gmsh, GPL-2.0-or-later).

## Changes in trellis

9 file(s) differ from upstream, marked "modified in trellis" below with both sha256 values, and 8 file(s) are new in trellis (no upstream), marked "new in trellis". Every other file is byte-identical to upstream.

- `recognizer/suggest.py`: lines 47-48 imported `recognizer` as a top-level package, which works only with `trellis_layout/` itself on `sys.path`; they now import relatively, with the script fallback the other recognizer modules use, so `trellis_layout.recognizer.suggest` imports by the package name. No other line changed in that step.
- D-LS-5: suggester follow-ups. `recognizer/suggest.py` gains a workspace-structure signal (reported, not scored), a `suggested_composition` field with `composition` kept as a deprecated alias, and the ranking order is unchanged; `tests/test_suggest.py` gains tests for the new signal and field; `tests/test_suggest_eval.py`'s expected top-1 for four seen trees was updated to match, with its docstring. `recognizer/suggest.py` carries both changes: the import change above, then this one.
- D-LP-3: the `lakehouse-partitions` profile 0.1.0 (proposed) is new in trellis, with its sample generator `samples/lakehouse_gen.py`, the committed sample list `samples/lakehouse_sample.paths.tsv` (seed 1) and three tests (`tests/test_lakehouse_profile.py`, `tests/test_lakehouse_gen.py`, and the data-dependent `tests/test_lakehouse_oracle.py`, which skips without `LAYOUT_CAE_TESTBED_DIR`). `samples/cae_testbed_lists.py` gains `--lakehouse`, which writes that test's path lists from a generated CAE testbed store; `SOURCES.md` gains the profile's sources.
- D-LP-3: `tests/test_cae_sweep_oracle.py`'s tier-3 test now asks for its path list (which skips when it was not made) before it reads the ground truth, so the oracle tests skip, rather than fail, when `LAYOUT_CAE_TESTBED_DIR` names a folder without the lists.
- `recognizer/recognize.py`: `finding_id` normalises the path to Unicode NFC before hashing it, so findings keep one id across hosts (macOS can return decomposed names where Linux returns composed ones). The path a finding reports is unchanged; ASCII paths keep their ids. No other line changed.
- Layout conformance parity with Egeria, step 1: `recognizer/egeria_layout.py` is new in trellis, the parity path, which reads a layout in Egeria's template form and judges a list of entries by the rules of Egeria's directory-layout check (Egeria-form findings and score; relevance never reaches it), refuses a token regex outside the subset Java and Python read the same way, and gives the misnamed hint beside an unexpected finding. `recognizer/listpaths.py` gains `walk_entries` and `--entries`, the parity path's input (dot entries, empty directories and symbolic links as entries, links never followed); its existing walk is unchanged. `tests/test_conformance_suite.py` is new in trellis and runs `conformance-suite/` (beside `trellis_layout/`). `recognizer/conformance.py`, `recognizer/grammar.py` and `recognizer/recognize.py` are unchanged.
- The shared regex subset closes the gaps a side-by-side Java 21 / Python probe found: `recognizer/egeria_layout.py` now refuses `(?#...)`, `\v`, `[\b]`, `\0` and other numeric escapes, and `\U`, and compiles tokens with `re.ASCII` so `\d` and `\D` match ASCII digits only, as Java's do; `tests/test_conformance_suite.py` gains a case per pattern. Both stay new in trellis.
- RE layout L1 (profiles of a user's own): `recognizer/layout_profile.py` gains `available_profiles(extra_dirs=())`, `shipped_profiles()` and `ProfileEntry`, and `load_profile` / `compose_profiles` gain a keyword-only `search_dirs`: an id is looked up in the shipped profiles and every search directory, and an id more than one file defines is refused, naming the files. `load_profile(id, profiles_dir)` behaves as before (J3b overlays included); with no folder, a bare id is a shipped profile. The new tests are `tests_pkg/test_profile_listing.py`.
- Layout conformance parity with Egeria, step 2: `recognizer/egeria_translate.py` is new in trellis, the translator, which writes a profile's conformance part (`path_grammar`, `allowed_only`, `required`) as Egeria's directory-layout template and lists what it does not carry with its gap row; a profile with no conformance part translates to nothing to publish. `tests/test_egeria_translate.py` is new in trellis: cae-sweep 0.1.0 translates byte for byte to the conformance suite's cae-sweep template.

## Files

`scripts/verify_provenance.py` checks every row: the file's sha256 must equal the "sha256 in trellis" column, a
"copied" row must have equal upstream and trellis sha256, a "modified in trellis" row different ones, and a "new in trellis"
row (a file trellis added, with no upstream) must have "—" in both upstream columns; no file may exist under `trellis_layout/`
beyond these rows and `__init__.py`. New public profiles are added here, not upstream: trellis-layout is the home of the recognizer
(D-LP-0), there are not two hand-edited masters (D-LP-1), and the upstream copy is frozen and then removed (D-LP-4).

| File (under `trellis_layout/`) | Upstream blob (git sha1) | Upstream sha256 | sha256 in trellis | Status |
|---|---|---|---|---|
| `DESIGN-M3-docs-site.md` | `264f19f7957bc0606f699f411e63316265a93b5c` | `599262332a63824b7ca1a80f7416bc0ca107cd5e248b193a362dcf3be5922439` | `599262332a63824b7ca1a80f7416bc0ca107cd5e248b193a362dcf3be5922439` | copied |
| `RE-BASELINE-J6.md` | `b9f24fa1d89651a1c93670264828427d85e207af` | `ab70698823ebc260f49fc40e53f138ef69259a5ccc9e9c37646b2005dea6ba46` | `ab70698823ebc260f49fc40e53f138ef69259a5ccc9e9c37646b2005dea6ba46` | copied |
| `README.md` | `a6b2bbae8de2731605fdda178197b1fa32c624c1` | `be2c63a33151327b0b85df57805be1b1b63f73969c7a9f00ddd448f7e2ef49e0` | `be2c63a33151327b0b85df57805be1b1b63f73969c7a9f00ddd448f7e2ef49e0` | copied |
| `SOURCES.md` | `2639ef64012bcc8dcc26e3dd5b6f3728177c7faa` | `28ef92abea3446d1b9f41f14740e3afc550106068124dc1004c7186a201b1ec2` | `fc2943237b4566dba171ddbef842df7d73ed19e6a9ab46c726361dbdcb0cf422` | modified in trellis |
| `conftest.py` | `23ebb9223e7162e6179c9efcbf8edd5c64fa4d6c` | `70ae67be4992fcc91f05afa21797eec980379c28d6581b96adc8788243e21ea5` | `70ae67be4992fcc91f05afa21797eec980379c28d6581b96adc8788243e21ea5` | copied |
| `profiles/bids-dataset.yaml` | `c6b0fe0636494a04162e5e55c8306fd8eedf8083` | `72bf262e820a3966ed3fe1c5173868191ff1531e5166bc297a6df9a3cf99e8e1` | `72bf262e820a3966ed3fe1c5173868191ff1531e5166bc297a6df9a3cf99e8e1` | copied |
| `profiles/cae-sweep.yaml` | `f75036f1464a76c7ea3839656d9f8fa465e3945c` | `bdc86f5443a9166912a62d8e0ec94f906ae6990d9ac43af462865ab101d7d1c8` | `bdc86f5443a9166912a62d8e0ec94f906ae6990d9ac43af462865ab101d7d1c8` | copied |
| `profiles/code-repo-conventions.yaml` | `b25f7cc9ed137462eeb2fbee98601afdd4961592` | `6b95aaca1ac113753527965bb4705472bd09e35ef840fba17a7faf90f123d8d1` | `6b95aaca1ac113753527965bb4705472bd09e35ef840fba17a7faf90f123d8d1` | copied |
| `profiles/code-repo.yaml` | `30319da23b3062fe88204c9e61d975042c6354a0` | `bcddd0f3628fe2ea59d9d41c7c82228851ebe49e57837fedaae34cb34171a7e5` | `bcddd0f3628fe2ea59d9d41c7c82228851ebe49e57837fedaae34cb34171a7e5` | copied |
| `profiles/docs-site.yaml` | `3e332867d34230e422ae2a5671885381d8dd0207` | `9db98a17fe291c3bd496abd2a7f50533768e1a103810a1fb6d745a9582a57230` | `9db98a17fe291c3bd496abd2a7f50533768e1a103810a1fb6d745a9582a57230` | copied |
| `profiles/egeria-workspace.yaml` | `f3c51fc9908e62b34995143e72cc52e190a2eab4` | `3107eff0dbf518b7b6f0b8437b2c96a2a8031b8a35f3b3461afc2bb2c54ebabe` | `3107eff0dbf518b7b6f0b8437b2c96a2a8031b8a35f3b3461afc2bb2c54ebabe` | copied |
| `profiles/fea-sweep.yaml` | `ebb339b36724fceb31a301a5f06dc54bfabdae2f` | `0a952f24317c14af291cf617c17f90405c9c5a87c3beca2b400ced430503f99b` | `0a952f24317c14af291cf617c17f90405c9c5a87c3beca2b400ced430503f99b` | copied |
| `profiles/generic-relevance.yaml` | `826b5be8a5fac5c57cef2de93113be2bafcdd36c` | `1efa9651c7fa9ec3cd2ea22aaeef352e43dadcdb1c3f19a21db09910401f275e` | `1efa9651c7fa9ec3cd2ea22aaeef352e43dadcdb1c3f19a21db09910401f275e` | copied |
| `profiles/lakehouse-partitions.yaml` | — | — | `cc5b76d809a55bb5526bd3339080c118f412990bd2c013d8673372a14a338dc9` | new in trellis |
| `profiles/samples/user-preferences-example.yaml` | `9f790356ca4f619670bc9f00f4be7fbc217d0dcc` | `4765ebf02459adb0e8ec4c6436730e74c56e0c22b2fd7779566a126e1c2c621c` | `4765ebf02459adb0e8ec4c6436730e74c56e0c22b2fd7779566a126e1c2c621c` | copied |
| `profiles/workspace-repo.yaml` | `e973389e5b59d2bcd8d6a2eafca3ed19c99a604f` | `dad5486adf066d2405238aded33cc34899cddc0fd321f5cbc096ce05228ddf58` | `dad5486adf066d2405238aded33cc34899cddc0fd321f5cbc096ce05228ddf58` | copied |
| `profiles/workspace-runtime-data.yaml` | `cf1706be3f59a1906cbe897dbe8f63dd7b4e68d0` | `d63e8e86b2eaea1c099211976fb682ce858f374993b1d4ccee0a621fd2ac672b` | `d63e8e86b2eaea1c099211976fb682ce858f374993b1d4ccee0a621fd2ac672b` | copied |
| `profiles/worktree-copies.yaml` | `c002fcbf6efc05f384d58decf58c752d521ac780` | `45c3086c38f0b219d09423e51d9116700158fbfdfca2a9f9cfbe42f42c04ff50` | `45c3086c38f0b219d09423e51d9116700158fbfdfca2a9f9cfbe42f42c04ff50` | copied |
| `recognizer/__init__.py` | `e69de29bb2d1d6434b8b29ae775ad8c2e48c5391` | `e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855` | `e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855` | copied |
| `recognizer/config_drift.py` | `4b7886ea3aeab32af8c63f56053ea936a52bfa6f` | `c243fc67f22abf2ec4863afee15c2db90fb42cce0c374b841fab96b7739d6ba0` | `c243fc67f22abf2ec4863afee15c2db90fb42cce0c374b841fab96b7739d6ba0` | copied |
| `recognizer/configuration.py` | `f9ad944fce4200ded0a11b608277ed748d146be6` | `89135b1ab7c32617563d2447e40e06663fcde606d156ab58d04dedeb7b36fe39` | `89135b1ab7c32617563d2447e40e06663fcde606d156ab58d04dedeb7b36fe39` | copied |
| `recognizer/conformance.py` | `cd7821025f9d9881c6010c133cfee4f2f92d2466` | `6b690d689977d8d22d78ff310dba60a030175cd136b812754cea0fc6cc805f2a` | `6b690d689977d8d22d78ff310dba60a030175cd136b812754cea0fc6cc805f2a` | copied |
| `recognizer/drift.py` | `ed6a729098a4bde0ced50b0297241851dabe8d42` | `16fac5a76392738c0cb05ae8572fbcf12af730e2ea6ba02acff0142cdaaeaf36` | `16fac5a76392738c0cb05ae8572fbcf12af730e2ea6ba02acff0142cdaaeaf36` | copied |
| `recognizer/egeria_layout.py` | — | — | `1c6d73f94d6240a7da5ad7fc82e78afe0998751d994ed1e17caabdb62a35ad2f` | new in trellis |
| `recognizer/egeria_translate.py` | — | — | `f9471922ac75ca37c0e9fb218dd6f6f575cf020d0c70115ec6ca50bbc5d2c8be` | new in trellis |
| `recognizer/gitlist.py` | `947fd724cf7225e9ea3c5010f1fb30d58dfeed39` | `4fb87ae2c14249b5ae96023a54e583ec73ce11c12b09820e8d58e92a96148ef0` | `4fb87ae2c14249b5ae96023a54e583ec73ce11c12b09820e8d58e92a96148ef0` | copied |
| `recognizer/grammar.py` | `1311fb98005a91e5f1b6a26bb425e28743e2f864` | `a77391206ba53b3b652ee750c09313de64c382bf16bf4cfa129641ea5c590e57` | `a77391206ba53b3b652ee750c09313de64c382bf16bf4cfa129641ea5c590e57` | copied |
| `recognizer/layout_profile.py` | `6a181aefa42fc7e1bc46c64f5d69f7a75d3b9d51` | `19e724d690f6271661cabcdbb6ccaa17440ca6e5ac2e0380f46d5659857a3b23` | `18f5ed21fd343e417f631b75fa545c06d52908b68b80ae6d1d95334c4913e34a` | modified in trellis |
| `recognizer/listpaths.py` | `dfa6e84a9e3a04182c094f38a261b4a0dfe3596a` | `88a3dad1b02fd04578a9019a477d2cc98ddd86825d194aa8191da83aa332363b` | `cb3779cb46ad187e8b15a81c9806b4f9d1bba52b725ff9d484c64ead54905419` | modified in trellis |
| `recognizer/manifests.py` | `805c40d4444337dc77d4a3e39d14ff7949286966` | `6fd8f0e28a8e63e9db5a537a015f013757eeeb7ab45f2cbab78e8132a7912889` | `6fd8f0e28a8e63e9db5a537a015f013757eeeb7ab45f2cbab78e8132a7912889` | copied |
| `recognizer/recognize.py` | `9101d344c67f9ab2fdd41735140b23825659a3b0` | `c5eacbba5d990d990cf21c9302d1df4d03f2d62f8bb8299d289b775876492ab3` | `85fe470314ac3eb13d7aa624a4405c550c757a9ed84c4d0dd4a9f397295d4658` | modified in trellis |
| `recognizer/suggest.py` | `52846f989b0a4bb46622a52696866675f2b3b807` | `17c635a2cc66e1def380e55d5ae8245be51dcb32ddf7d347c6f6da0fb4f55de0` | `c21f71395e05a3dbff7ae3861b116dd889c6fb22e41e6ed694768dc42ef07546` | modified in trellis |
| `samples/bids_gen.py` | `e95d6563d3f3cde322ec2b551bd4ab49a9aa5788` | `1ecee37f8c5df63d0fb75f7472835212e10b91473c0e92c6dc5f4935cc06c0c8` | `1ecee37f8c5df63d0fb75f7472835212e10b91473c0e92c6dc5f4935cc06c0c8` | copied |
| `samples/cae_sweep_fixture.paths.tsv` | `30508fff67aa5375d4819311ec5957adbefcc357` | `8047c7625bfa98faa5e6d722d9384196f98d2da8e96f9509b149204c417f170f` | `8047c7625bfa98faa5e6d722d9384196f98d2da8e96f9509b149204c417f170f` | copied |
| `samples/cae_testbed_lists.py` | `7d4a2ff8767dfb9925673827960a6ea4620e932c` | `8c01e0c9342d910afabf8cc1d1829190166210737a9acc934253910256b9c61c` | `bd40e59a0c81b9fa718be0cac137b24ebb8bf029c53e939c6980d7464072611a` | modified in trellis |
| `samples/ds000117/dataset_description.json` | `405983638d3b21510bdca7d99d7337c824a4adb3` | `0641fe473dad3cfd8e91bf1f0802d2800eb4e63f1e0c23aa9303fd7fe871a162` | `0641fe473dad3cfd8e91bf1f0802d2800eb4e63f1e0c23aa9303fd7fe871a162` | copied |
| `samples/ds000117/paths.tsv` | `0d43e2f9539da132381f18a72b70bbbc2e4b3938` | `11a2d32698c0d608710b24aa3166454365f3328d8c25d251b2bde39c72d8e1d9` | `11a2d32698c0d608710b24aa3166454365f3328d8c25d251b2bde39c72d8e1d9` | copied |
| `samples/fea_sweep_gen.py` | `1b9761ca0271086e01afa36ae1855ce683b89372` | `fcf9f3155e10fc5d8658fd680fa5f9c7b537d94812d2ee61acaa781eb9fbfce8` | `fcf9f3155e10fc5d8658fd680fa5f9c7b537d94812d2ee61acaa781eb9fbfce8` | copied |
| `samples/lakehouse_gen.py` | — | — | `aff7bbdf6cfeee0093a9dfb79fbb4e713453870532a4c0b57412395bd3bb3963` | new in trellis |
| `samples/lakehouse_sample.paths.tsv` | — | — | `6ddb475c702d863c820bc4941de8c83a2f0ad5ce77407c9c78ca694e3ca147d2` | new in trellis |
| `samples/specs/drift-a.yaml` | `5bd56e5f8342dec3b9d6be25e43dcf844325ffb5` | `1bf4e9cfc7ca03d937ce02a33479aa36e84ecf95a7606a0c85203830f1119384` | `1bf4e9cfc7ca03d937ce02a33479aa36e84ecf95a7606a0c85203830f1119384` | copied |
| `samples/specs/drift-b.yaml` | `ad358cf905e098cf6b8213937de8e372938a1c2a` | `09cdeffbe034c545f761839673cec88ebc9985518ad0bbd1cafb929ca93cd619` | `09cdeffbe034c545f761839673cec88ebc9985518ad0bbd1cafb929ca93cd619` | copied |
| `samples/specs/fea-a.yaml` | `7d515a93aa5bbfa9b6bb288744a5405a84912bfb` | `c6c2a6f4c20ce95a62bfbf32e3fe2b1497523afe801bc3d503b4eb374b73d522` | `c6c2a6f4c20ce95a62bfbf32e3fe2b1497523afe801bc3d503b4eb374b73d522` | copied |
| `samples/specs/fea-b.yaml` | `34da91e172512442d558fc019dcd673975bc826f` | `e44aa5861fc667455f5ef116370aac88dcfac712a2dda642653db85f55b63bd1` | `e44aa5861fc667455f5ef116370aac88dcfac712a2dda642653db85f55b63bd1` | copied |
| `scoring/__init__.py` | `2833bb014f279b8b72f5788832e1796fe6911e58` | `e812a6839eb8deaa377a69f0b2511aafee6a4667dda97b02d4ff14e13d81452f` | `e812a6839eb8deaa377a69f0b2511aafee6a4667dda97b02d4ff14e13d81452f` | copied |
| `scoring/effective_key.py` | `b7e6ee241be8e2aebaf74187341ec8bd4cec43c4` | `4f37c3d73662626728f1341b85cefb4b3edc0da6e223350d1106193773be2732` | `4f37c3d73662626728f1341b85cefb4b3edc0da6e223350d1106193773be2732` | copied |
| `tests/census_egeria_v6.json` | `6c23a8d9756aa187b28214764640e1ae1fb79772` | `bcfbf65b87b6c8729e91f56690b4b8f81ada324dba95bc0714821edd355e9287` | `bcfbf65b87b6c8729e91f56690b4b8f81ada324dba95bc0714821edd355e9287` | copied |
| `tests/test_bids_gen.py` | `5ade99d165b736754f445461d5ae32cff383a776` | `d9f5bc22352dd0c12add5291a67876f8fb0f57fa9f78617c6d1c7db7585d01a8` | `d9f5bc22352dd0c12add5291a67876f8fb0f57fa9f78617c6d1c7db7585d01a8` | copied |
| `tests/test_bids_profile.py` | `a49deae18aa9ef24d755b4db59d0566431f72654` | `e00560dcfd1b4f9c29c71580c10b55c56be2c8dab95bd962a9d5d7374a64ecd2` | `e00560dcfd1b4f9c29c71580c10b55c56be2c8dab95bd962a9d5d7374a64ecd2` | copied |
| `tests/test_cae_sweep_oracle.py` | `4f58c692eefa30a3169bb7b021563931e26487be` | `dcebbbd86e0fdfa156ea7bece5b6cb93b45c413a2355d389fb994d115f9aca15` | `e8e3a16cc358021fa4314f95083599a82ffa91339193b8e2b68449f6136c68fb` | modified in trellis |
| `tests/test_cae_sweep_profile.py` | `b73b672281c748780801ffe3529580d51ad9c9d0` | `844f6f33c44297b0f284e53d282e755627e2de82982fd13c4e1f509ae037d463` | `844f6f33c44297b0f284e53d282e755627e2de82982fd13c4e1f509ae037d463` | copied |
| `tests/test_conformance_suite.py` | — | — | `d1e0d8dc007ade9db086794eaa0333e7167272e92dfb500df65a166e8418ed43` | new in trellis |
| `tests/test_d.py` | `28bdcb96e6f2b131177517b6abdbc4078e5d5924` | `827d372a3802f955d4def2bdd8284fc8b777e19e55b8914d7b4b4d523d39dab2` | `827d372a3802f955d4def2bdd8284fc8b777e19e55b8914d7b4b4d523d39dab2` | copied |
| `tests/test_drift.py` | `eab8012b34808402f4beb7d67da414a1a546764c` | `b92ef147bfdb37440164eadde6ebb3e2ac67f314f6ff1ad33faeb871ebc16eab` | `b92ef147bfdb37440164eadde6ebb3e2ac67f314f6ff1ad33faeb871ebc16eab` | copied |
| `tests/test_e.py` | `1276140b8aa505c10cb719c26774e3e45ab4a899` | `13df12a15bce54ab017404876983015ef53c379ee6f2d57e66f1d8a65eb59c27` | `13df12a15bce54ab017404876983015ef53c379ee6f2d57e66f1d8a65eb59c27` | copied |
| `tests/test_egeria_translate.py` | — | — | `7d1e32ce4f15df30caa0793ef3d0305c1426a417d02c4a56aadf97b49723542a` | new in trellis |
| `tests/test_f.py` | `6fbf393a6266025cab21cb3bc2b4a1d572fe98ab` | `9fc9d79669bb652324b3199a4d9b173e32bf84232c2e4efe164dab17db222554` | `9fc9d79669bb652324b3199a4d9b173e32bf84232c2e4efe164dab17db222554` | copied |
| `tests/test_fea_conformance.py` | `02b4b422260f2b855e0c01760683e9986d71e978` | `a66bb915b4eb39ae64b54a657993eef7222657b4d58eff1428c242498d8623e6` | `a66bb915b4eb39ae64b54a657993eef7222657b4d58eff1428c242498d8623e6` | copied |
| `tests/test_fea_profile.py` | `99c5faaf49ae955cf626898b93a477305b2764b1` | `c2053c0e548752bbeba1f3c82d30992433ad89b9bc185a9379bc5ea5a25dbfef` | `c2053c0e548752bbeba1f3c82d30992433ad89b9bc185a9379bc5ea5a25dbfef` | copied |
| `tests/test_fea_sweep_gen.py` | `e42b9308b17f29540b3f925f51c5d8591d658fda` | `9164251794b3367207521882d0b2e2c6a7668ed7166a5804abd3101f6b2d1c68` | `9164251794b3367207521882d0b2e2c6a7668ed7166a5804abd3101f6b2d1c68` | copied |
| `tests/test_fea_sweep_gen_cli.py` | `d46ebd493f03f556e04a8e692fb5a83b4b95fed1` | `2f2f06e1dba0d15d199879e65a5c6c196961da74fa5582dc1d9498d4ba1fd6b8` | `2f2f06e1dba0d15d199879e65a5c6c196961da74fa5582dc1d9498d4ba1fd6b8` | copied |
| `tests/test_g.py` | `9d5225538bf9d6eaed1e178d280b95075bb5a1ec` | `d45e288e6a59597c9c937d6c550467ec6799a20309f78bef37475c4b69cdd712` | `d45e288e6a59597c9c937d6c550467ec6799a20309f78bef37475c4b69cdd712` | copied |
| `tests/test_gfix.py` | `bbe6c04d82dfc9f0c0dcbd798866675d835abade` | `aac3410bf7a4dc118618681e6757a1d60a33dc2c362f9ccb551dfc1dcf72417e` | `aac3410bf7a4dc118618681e6757a1d60a33dc2c362f9ccb551dfc1dcf72417e` | copied |
| `tests/test_grammar.py` | `9ce6e5f90041c46e83898d17d754526a595d6dfb` | `a211834c9b65607ab6ba5cb2ea0c9e9c4a2f383db5b5c4f7401bd08b81e4bd5c` | `a211834c9b65607ab6ba5cb2ea0c9e9c4a2f383db5b5c4f7401bd08b81e4bd5c` | copied |
| `tests/test_h.py` | `819ee770a6b4ac36a559a3354a25083317b9aa5a` | `aa6a8e3a250ea2948480569ff4b8d427065b90087169719fbd7db6da7c3b8569` | `aa6a8e3a250ea2948480569ff4b8d427065b90087169719fbd7db6da7c3b8569` | copied |
| `tests/test_i.py` | `d7d25466800f386584dccc06ea2e8567147aab03` | `b0e0abfb7161ea9fc14ca7a414b31fa967b8eae8c37fc665a49cdc63d864438f` | `b0e0abfb7161ea9fc14ca7a414b31fa967b8eae8c37fc665a49cdc63d864438f` | copied |
| `tests/test_j.py` | `69f61b736386a17a804fd516917b78c9f8772155` | `c23cabf5a5cc399bec6f0e708a549a64c9ccdff8c76e7f9859ddb796fde219fb` | `c23cabf5a5cc399bec6f0e708a549a64c9ccdff8c76e7f9859ddb796fde219fb` | copied |
| `tests/test_j4.py` | `b0e00919d63eaa6123b010ea595e557c0a2006ec` | `0d321b6e8ae4134e9e1b3889861367c1b98d21740482c47e603c11cffc6649fe` | `0d321b6e8ae4134e9e1b3889861367c1b98d21740482c47e603c11cffc6649fe` | copied |
| `tests/test_j5.py` | `7ff01eb7bf80763ab0852702e91d02e8a406c04e` | `2f5277ba58ef87755b41beb0fd8128cc5547516f3739119c9a7ad6f445aeccdb` | `2f5277ba58ef87755b41beb0fd8128cc5547516f3739119c9a7ad6f445aeccdb` | copied |
| `tests/test_j6.py` | `cc0dda5babf07477e2560ec85b63591a2e485954` | `cb98f36f2bd2d9946c6691d7c148e69d318eeede6b41fdb468c41596f732d257` | `cb98f36f2bd2d9946c6691d7c148e69d318eeede6b41fdb468c41596f732d257` | copied |
| `tests/test_k1.py` | `e3bf70d6d2263ce22325e4f79827d962c61c9601` | `08b9153950c0b61774a57d39ced4787565c08bf9572aacea095570b2b85350c2` | `08b9153950c0b61774a57d39ced4787565c08bf9572aacea095570b2b85350c2` | copied |
| `tests/test_lakehouse_gen.py` | — | — | `2403bf305410a05e877724c1219b68e4f75156f1caaae787688ab881312fd67d` | new in trellis |
| `tests/test_lakehouse_oracle.py` | — | — | `9bd6ebb499f724a272570b0040b3d291c86423e3069f4f008cf175bd2292dc35` | new in trellis |
| `tests/test_lakehouse_profile.py` | — | — | `440f0a0cd82b4437e0497887192cbcf0657d9bcbfc3d0ebf4f47525f7582ed48` | new in trellis |
| `tests/test_m1.py` | `6caa71dd4df9b6eec47fc7c249666f24ad335c2e` | `2b5fd3a53489b5c8483d89dc42abe97980290465da7e7710a8253a8a6a21612e` | `2b5fd3a53489b5c8483d89dc42abe97980290465da7e7710a8253a8a6a21612e` | copied |
| `tests/test_m2.py` | `e5108db05c5f911e435c109fe5717c7982559a34` | `e07ffcf050fbf00d26f2ed0539eb1193c04f98affaf9a077283cd1328ab2b79d` | `e07ffcf050fbf00d26f2ed0539eb1193c04f98affaf9a077283cd1328ab2b79d` | copied |
| `tests/test_m3.py` | `4790162950c92c54fbba772ea834ab5eed611700` | `b08dc34f594800b4e3a9d285e568ce9b91ad0a396148bf2f9190e0e260cecb67` | `b08dc34f594800b4e3a9d285e568ce9b91ad0a396148bf2f9190e0e260cecb67` | copied |
| `tests/test_m5.py` | `3689634ee72cabb15e602a19528dd9f74fecf2be` | `b6244bbe8e4242ad5eedea13e5cd658d6a543a82ec7189af6cc426ee2be984a1` | `b6244bbe8e4242ad5eedea13e5cd658d6a543a82ec7189af6cc426ee2be984a1` | copied |
| `tests/test_m5b.py` | `e62cacb8540e82dacab45694aae71ea30b3aaa2c` | `4a939557208a7dc0460f9c80f6dfc663af0a247e005ad14d156a2e0d89bbe662` | `4a939557208a7dc0460f9c80f6dfc663af0a247e005ad14d156a2e0d89bbe662` | copied |
| `tests/test_m5c.py` | `20fbf8f78f16d3793fc3c6bdd91d8a09d96a8f3e` | `a32e034385d60103eb453218735812cf957272d6c2b9974536f30030e62e1f30` | `a32e034385d60103eb453218735812cf957272d6c2b9974536f30030e62e1f30` | copied |
| `tests/test_m6.py` | `3506269fec7d56963814a05eda614329d352b34f` | `64f6bf74e7b141b240ff00813c26c8a54ef7eef1bcb2b7601738edf8811a7466` | `64f6bf74e7b141b240ff00813c26c8a54ef7eef1bcb2b7601738edf8811a7466` | copied |
| `tests/test_m7.py` | `f87fb23d295fb8a6e4b706508e104438658335d9` | `e2af0555a1db752dd1c2b9b460c55029b01263f88972a780dee8ff3febe91510` | `e2af0555a1db752dd1c2b9b460c55029b01263f88972a780dee8ff3febe91510` | copied |
| `tests/test_n1.py` | `342f43d03d24eccecfe8bba89339984631a758fe` | `e11a7699393f1aa0e301cf376281302200dbdc2124dca7641c5ffc4340617b06` | `e11a7699393f1aa0e301cf376281302200dbdc2124dca7641c5ffc4340617b06` | copied |
| `tests/test_n2.py` | `0ac99b8172fe6fcb3689866e3cc616ec7153cee5` | `83dd953c83a2b38c3712a3f11e6b774273cf9b61ac5dc139939381226447b76b` | `83dd953c83a2b38c3712a3f11e6b774273cf9b61ac5dc139939381226447b76b` | copied |
| `tests/test_n3.py` | `e6128b868d1dad387a255559906ab76ea60ec418` | `5db9afd037c977477b33b3acb1e5307f389a7d85c0ac64a2a35d917b147baa09` | `5db9afd037c977477b33b3acb1e5307f389a7d85c0ac64a2a35d917b147baa09` | copied |
| `tests/test_n4.py` | `21dad58cfa03510822a93d227a0c975397ef0a46` | `bf816d6f316f3825859507dbe0d08cf63fcf352e668c67261878cfd28002a899` | `bf816d6f316f3825859507dbe0d08cf63fcf352e668c67261878cfd28002a899` | copied |
| `tests/test_n5.py` | `a5b1e096bae620901b7fe2df4d9e27fcd0c8e42f` | `bc0ac00fd8a385916855359e2a0504871178dd61303d8e870db727ac59a7ec56` | `bc0ac00fd8a385916855359e2a0504871178dd61303d8e870db727ac59a7ec56` | copied |
| `tests/test_n6.py` | `836350508baf63742bab8c729e81bf47c0ff7ebe` | `190bcf464388d8549d4e3313c46f945e851a5d06e802a785e391b202d43e4a0c` | `190bcf464388d8549d4e3313c46f945e851a5d06e802a785e391b202d43e4a0c` | copied |
| `tests/test_notebook04a.py` | `8d5ec94368d28ba39f8d70bc9d94e8901d22fdc3` | `8924b472312effaaeb0fa254865a90cc72fea424591f3f0c8bcf635e1fbb175a` | `8924b472312effaaeb0fa254865a90cc72fea424591f3f0c8bcf635e1fbb175a` | copied |
| `tests/test_notebook05.py` | `13a1c1bbb0f6dfa6722e19c1111f15b9f1f74a9e` | `5fdbbd83306e1cdb182fbda4594a59acfd2610f605433349df3c8e0d0f57c857` | `5fdbbd83306e1cdb182fbda4594a59acfd2610f605433349df3c8e0d0f57c857` | copied |
| `tests/test_numbers_egeria_v6.py` | `3958d26eaa31b4eda34d177dd6577b98569570be` | `01be663ddce5cdf2e984aeb2f08c1c303ef79a9a6121b8c64abe697a532d3720` | `01be663ddce5cdf2e984aeb2f08c1c303ef79a9a6121b8c64abe697a532d3720` | copied |
| `tests/test_profile.py` | `23ca45c6310fd21daab8de274e2730bb42313869` | `a224005b61c1d1cd4e99f256d2a8114f0540b37eebac65f7c0440cbcc027af57` | `a224005b61c1d1cd4e99f256d2a8114f0540b37eebac65f7c0440cbcc027af57` | copied |
| `tests/test_recognize.py` | `79b82597b378028c1b0efe4bfa7eab54d63a1391` | `e5554a4b4622ff753c845f0e6310ce45915d2b8ce227b2abdbddc015cb246879` | `e5554a4b4622ff753c845f0e6310ce45915d2b8ce227b2abdbddc015cb246879` | copied |
| `tests/test_suggest.py` | `5e49ec6e3a9a0f8fc432dba79811798de5f5e77e` | `3ab27802d8ea288da764d081b47af0760fc5905075c108a453a98b609af0e620` | `c7b112589eee28a495fc1ee78f31488af54957c3c1d3cd88f365b38659a737f4` | modified in trellis |
| `tests/test_suggest_eval.py` | `e21015e29fd98f6700cef646418dd7ff5074da34` | `2cc5f8231bcce69bb69740289d9a5aa78a1569aafa47ad8beed1edec4596dce4` | `09aef3b7d2217d785105eba5aec02d38c607989b97cc1672e441a84ff63216dc` | modified in trellis |
