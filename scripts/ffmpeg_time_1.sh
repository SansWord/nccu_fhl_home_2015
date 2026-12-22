ffmpeg -i ./total.m4a -map 0 -f segment -segment_time 180 -reset_timestamps 1 -c copy "$output%03d.m4a


ffmpeg -i ./total.m4a -map 0 -f segment -segment_time 180 -reset_timestamps 1 -c copy output%03d.m4a