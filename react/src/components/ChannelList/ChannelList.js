import React, { useState } from "react";
import { ListGroup } from "react-bootstrap";
import { channelLabel } from "../../channelData";
import "./ChannelList.css";

function Thumbnail({ channel }) {
  const [failed, setFailed] = useState(false);
  return channel.thumbnail && !failed ? (
    <img src={channel.thumbnail} alt={`${channel.id} 미리보기`} onError={() => setFailed(true)} />
  ) : <div className="thumbnail-placeholder">미리보기 없음</div>;
}

const ChannelList = ({ channels, selectedId, onSelectChannel }) => (
  <ListGroup horizontal>
    {channels.map(channel => (
      <ListGroup.Item as="button" type="button" action key={channel.id}
        active={channel.id === selectedId} onClick={() => onSelectChannel(channel)} className="channel-item">
        <Thumbnail key={channel.thumbnail || channel.id} channel={channel} />
        <span>{channel.id}</span><small className="channel-status">{channelLabel(channel)}</small>
      </ListGroup.Item>
    ))}
  </ListGroup>
);
export default ChannelList;
