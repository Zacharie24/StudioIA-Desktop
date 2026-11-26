import pytest
from modules.youtube_analyzer.youtube_library import video_format

@pytest.mark.parametrize('duration,width,height,expected',[
    ('PT45S',1080,1920,'short'),('PT3M',1080,1080,'short'),
    ('PT3M1S',1080,1920,'long'),('PT45S',1920,1080,'long'),
    ('PT2H30M',0,0,'long'),('PT42S',0,0,'short'),('P0D',0,0,'unknown'),
])
def test_format(duration,width,height,expected):
    detail={'contentDetails':{'duration':duration},'fileDetails':{'videoStreams':[{'widthPixels':width,'heightPixels':height}]}}
    result=video_format(detail)
    assert result['video_format']==expected
    assert result['format_estimated']
