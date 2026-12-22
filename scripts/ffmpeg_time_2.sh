ffmpeg -i ./total.m4a -map 0 

-f segment 
-segment_time 180 
-reset_timestamps 1 

-c copy output%03d.m4a

ffmpeg -ss 01:38:28 -i ./total.m4a -t 00:00:30 -acodec copy test_me.m4a
000
032: 02:28 
036: 01:42
01:38:28
5908