Table A: II and simulation result

| kernel | nodes | bound | PF + PF | PF + MRRG | SA + PF | SA + MRRG | CP-SAT + PF | CP-SAT + MRRG |
|---|---|---|---|---|---|---|---|---|
| trmm | 11 | 4 | II 4 PASS | II 4 PASS | II 4 PASS | II 4 PASS | II 4 PASS | II 4 PASS |
| sum | 18 | 4 | II 4 PASS | II 4 PASS | II 4 PASS | II 4 PASS | II 4 no route (FAIL) | II 4 PASS |
| array_add | 20 | 4 | II 4 PASS | II 4 PASS | II 5 PASS | II 5 PASS | II 4 PASS | II 4 PASS |
| fir | 21 | 4 | II 4 PASS | II 4 PASS | II 5 PASS | II 5 PASS | II 4 no route (FAIL) | II 4 PASS |
| conv2 | 22 | 4 | II 4 PASS | II 4 PASS | II 4 PASS | II 4 PASS | II 4 no route (FAIL) | II 4 PASS |
| mac | 22 | 4 | II 4 PASS | II 4 PASS | II 4 PASS | II 4 PASS | II 4 PASS | II 4 PASS |
| hpcg | 24 | 4 | II 4 PASS | II 4 PASS | II 4 PASS | II 4 PASS | II 4 PASS | II 4 PASS |
| array_cond | 25 | 4 | II 4 PASS | II 4 PASS | II 5 PASS | II 5 no route (UNKNOWN) | II 4 no route (FAIL) | II 4 PASS |
| gemm_w1 | 26 | 4 | II 5 PASS | II 5 PASS | II 5 PASS | II 5 PASS | II 4 no route (FAIL) | II 4 PASS |
| microspeech_1 | 26 | 4 | II 6 PASS | II 6 PASS | II 5 PASS | II 5 PASS | II 4 no route (FAIL) | II 4 694259/101 |
| conv3 | 28 | 4 | II 4 PASS | II 4 PASS | II 5 PASS | II 5 PASS | II 4 no route (FAIL) | II 4 PASS |
| mults2 | 34 | 4 | II 4 PASS | II 4 PASS | II 4 PASS | II 4 PASS | II 4 no route (FAIL) | II 4 PASS |
| mults1 | 36 | 6 | II 6 PASS | II 6 PASS | II 6 PASS | II 6 PASS | II 6 PASS | II 6 PASS |
| mac2 | 37 | 4 | II 5 PASS | II 5 no route (UNKNOWN) | II 6 PASS | II 6 no route (UNKNOWN) | II 4 PASS | II 4 PASS |
| conv2d_2x2 | 39 | 4 | II 4 PASS | II 4 no route (UNKNOWN) | II 4 PASS | II 4 PASS | II 4 PASS | II 4 PASS |
| gemm | 49 | 9 | II 9 PASS | II 9 no route (UNKNOWN) | II 9 PASS | II 9 no route (UNKNOWN) | II 9 no route (FAIL) | II 9 no route (INFEASIBLE) |
| microspeech_4 | 50 | 8 | II 8 PASS | II 8 no route (UNKNOWN) | II 8 PASS | II 8 no route (UNKNOWN) | II 8 no route (FAIL) | II 8 no route (INFEASIBLE) |
| gemm_w2 | 58 | 7 | II 7 PASS | II 7 no route (UNKNOWN) | II 8 PASS | II 8 no route (UNKNOWN) | II 7 no route (FAIL) | II 7 no route (UNKNOWN) |
| microspeech_2 | 62 | 7 | II 9 PASS | II 9 no route (UNKNOWN) | II 10 PASS | II 10 no route (UNKNOWN) | II 7 no route (FAIL) | II 7 no route (INFEASIBLE) |
| conv2d_3x3 | 70 | 5 | II 6 PASS | II 6 no route (UNKNOWN) | II 6 PASS | II 6 no route (UNKNOWN) | II 6 3126/36 | II 6 no route (INFEASIBLE) |
| gemm_w3 | 79 | 8 | II 9 PASS | II 9 no route (UNKNOWN) | II 9 PASS | II 9 no route (UNKNOWN) | II 8 no route (FAIL) | II 8 no route (INFEASIBLE) |
| microspeech_3 | 80 | 8 | II 8 PASS | II 8 no route (UNKNOWN) | II 8 PASS | II 8 no route (UNKNOWN) | II 8 no route (FAIL) | II 8 no route (UNKNOWN) |

Table B: seconds, placement + routing = total

| kernel | PF + PF | PF + MRRG | SA + PF | SA + MRRG | CP-SAT + PF | CP-SAT + MRRG |
|---|---|---|---|---|---|---|
| trmm | 0.9+0.1=1.0 | 0.9+32=33 | 1.1+0.1=1.2 | 1.1+32=33 | 17+0.1=17 | 17+18=36 |
| sum | 3.2+0.1=3.3 | 3.2+112=115 | 3.3+0.1=3.4 | 3.3+112=115 | 150+0.3=150 | 150+104=253 |
| array_add | 5.1+0.1=5.2 | 5.1+169=174 | 26+0.2=26 | 26+577=603 | 29+0.2=29 | 29+60=88 |
| fir | 6.7+0.4=7.1 | 6.7+910=917 | 29+0.3=30 | 29+909=938 | 46+0.1=46 | 46+44=90 |
| conv2 | 2.8+0.2=3.0 | 2.8+334=337 | 2.7+0.2=2.9 | 2.7+334=337 | 175+0.1=176 | 175+80=255 |
| mac | 3.6+0.2=3.8 | 3.6+351=355 | 5.0+0.2=5.2 | 5.0+351=356 | 824+0.4=824 | 824+151=974 |
| hpcg | 7.0+0.3=7.3 | 7.0+348=355 | 6.9+0.3=7.2 | 6.9+348=355 | 901+0.4=902 | 901+105=1006 |
| array_cond | 9.9+0.5=10 | 9.9+915=925 | 39+0.3=39 | 39+917=956 | 903+0.1=903 | 903+325=1228 |
| gemm_w1 | 68+0.5=69 | 68+914=982 | 34+0.4=34 | 34+913=947 | 901+0.2=901 | 901+107=1009 |
| microspeech_1 | 35+0.4=35 | 35+497=532 | 37+0.4=37 | 37+326=363 | 902+0.3=902 | 902+147=1048 |
| conv3 | 4.8+0.3=5.1 | 4.8+753=757 | 26+0.3=26 | 26+917=943 | 901+0.0=901 | 901+388=1290 |
| mults2 | 7.3+0.3=7.6 | 7.3+913=920 | 6.7+0.3=7.0 | 6.7+913=920 | 902+0.5=902 | 902+372=1274 |
| mults1 | 518+0.2=519 | 518+894=1413 | 613+0.2=613 | 613+894=1507 | 930+0.9=931 | 930+919=1848 |
| mac2 | 1093+0.4=1093 | 1093+922=2015 | 50+0.4=51 | 50+928=978 | 902+4.2=906 | 902+668=1570 |
| conv2d_2x2 | 13+0.3=13 | 13+912=924 | 5.5+0.2=5.7 | 5.5+912=917 | 910+1.8=912 | 910+911=1821 |
| gemm | 100+0.4=100 | 100+962=1061 | 56+0.3=56 | 56+953=1009 | 903+0.4=903 | 903+77=980 |
| microspeech_4 | 46+0.2=46 | 46+940=986 | 25+0.4=25 | 25+954=978 | 903+0.1=904 | 903+66=969 |
| gemm_w2 | 53+0.3=53 | 53+929=982 | 67+0.7=68 | 67+962=1029 | 913+0.8=914 | 913+941=1854 |
| microspeech_2 | 288+0.5=289 | 288+948=1236 | 250+0.6=250 | 250+958=1207 | 903+0.5=904 | 903+96=999 |
| conv2d_3x3 | 24+0.3=25 | 24+926=951 | 61+0.5=62 | 61+937=999 | 1804+17=1821 | 1804+77=1881 |
| gemm_w3 | 130+0.3=131 | 130+952=1082 | 71+0.3=71 | 71+968=1038 | 904+0.2=904 | 904+150=1054 |
| microspeech_3 | 23+0.3=23 | 23+960=982 | 23+0.3=23 | 23+960=983 | 903+0.8=904 | 903+953=1856 |

| combination | pass | no placement | no routing | emit fail | wrong values / sim abort | median place s | median route s | median total s | max total s |
|---|---|---|---|---|---|---|---|---|---|
| PF + joint | 22/22 | 0 | 0 | 0 | 0 | 23 | 0.0 | 23 | 1093 |
| SA + joint | 22/22 | 0 | 0 | 0 | 0 | 29 | 0.0 | 29 | 613 |
| PF + PF | 22/22 | 0 | 0 | 0 | 0 | 23 | 0.3 | 23 | 1093 |
| PF + MRRG | 13/22 | 0 | 9 | 0 | 0 | 23 | 913 | 925 | 2015 |
| SA + PF | 22/22 | 0 | 0 | 0 | 0 | 29 | 0.3 | 30 | 613 |
| SA + MRRG | 13/22 | 0 | 9 | 0 | 0 | 29 | 913 | 947 | 1507 |
| CP-SAT + PF | 7/22 | 0 | 14 | 0 | 1 | 902 | 0.4 | 903 | 1821 |
| CP-SAT + MRRG | 14/22 | 0 | 7 | 0 | 1 | 902 | 147 | 1048 | 1881 |

SA placement identical to PathFinder's: 8/22; different on: array_add, fir, array_cond, gemm_w1, microspeech_1, conv3, mac2, conv2d_2x2, gemm, microspeech_4, gemm_w2, microspeech_2, conv2d_3x3, gemm_w3
SA II differs from PathFinder's on: array_add (5 vs 4), fir (5 vs 4), array_cond (5 vs 4), microspeech_1 (5 vs 6), conv3 (5 vs 4), mac2 (6 vs 5), gemm_w2 (8 vs 7), microspeech_2 (10 vs 9)
